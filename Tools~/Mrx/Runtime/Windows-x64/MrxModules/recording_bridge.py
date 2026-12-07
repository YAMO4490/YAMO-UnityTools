"""Streamingle 기록 TCP 연결과 같은 LAN에서의 자동 검색.

GUI의 기존 Session을 주입한다. 이 서버는 녹화를 시작/중지하지 않는다.
NDJSON protocol=streamingle.recording.v1, 명시 모드 기본 127.0.0.1:18743.
"""
from __future__ import annotations

import copy
import hashlib
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import sys
import threading
import tempfile
import time
import uuid

PROTOCOL = "streamingle.recording.v1"
DISCOVERY_PORT = 18744
DISCOVERY_REQUEST = "streamingle.mmrp.discover"
DISCOVERY_RESPONSE = "streamingle.mmrp.discover.response"
DISCOVERY_VERSION = 1
INSTANCE_ID = uuid.uuid4().hex
PRIVATE_LAN_RANGES = tuple(ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
MAX_MESSAGE_BYTES = 1024 * 1024
UINT64_MAX = 18446744073709551615
SIGNED_INT64_MIN = -9223372036854775808
SIGNED_INT64_MAX = 9223372036854775807
UNSIGNED_CLOCK_DIAGNOSTICS = frozenset(("clockUncertaintyNs", "clockSampleAgeNs",
    "clockSampleSourceSteadyClockNs", "clockRoundTripNs", "clockMonotonicAdjustmentNs"))
KINDS = {"event": "event", "snapshot": "snapshot", "registry": "adapter_registry", "manifest": "session_manifest"}
H264_ALL_INTRA_FIELDS = {
    "bitstreamFormat": "annex_b",
    "frameDependency": "all_intra",
    "maxBFrames": 0,
    "parameterSets": "in_band_each_access_unit",
}


def _is_private_lan_address(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return isinstance(ip, ipaddress.IPv4Address) and any(ip in network for network in PRIVATE_LAN_RANGES)


def _private_interface_entries():
    """현재 동작 중인 RFC1918 IPv4 NIC와 on-link 대역. 조회 실패는 원격 접근 거부다."""
    try:
        from PySide6 import QtNetwork
        interface_type = QtNetwork.QNetworkInterface
        found = set()
        for interface in interface_type.allInterfaces():
            flags = interface.flags()
            if not (flags & interface_type.InterfaceFlag.IsUp and
                    flags & interface_type.InterfaceFlag.IsRunning) or flags & interface_type.InterfaceFlag.IsLoopBack:
                continue
            for entry in interface.addressEntries():
                local = entry.ip().toString()
                prefix = entry.prefixLength()
                if _is_private_lan_address(local) and 0 < prefix <= 32:
                    found.add((local, ipaddress.ip_network(f"{local}/{prefix}", strict=False)))
        return tuple(sorted(found, key=lambda item: (item[0], str(item[1]))))
    except Exception:
        # 네트워크 정보 조회에 실패하면 loopback만 사용한다.
        return ()


def _private_on_link(peer, interfaces=None):
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    if not isinstance(address, ipaddress.IPv4Address):
        return False
    if address.is_loopback:
        return True
    if not _is_private_lan_address(address):
        return False
    if interfaces is None:
        interfaces = _private_interface_entries()
    return any(address in network for _, network in interfaces)


def h264_all_intra_declared(header):
    """Legacy H.264 remains storable, but only this contract is independently seekable."""
    if header.get("codec") != "h264": return False
    present = H264_ALL_INTRA_FIELDS.keys() & header.keys()
    if not present: return False
    if any(header.get(field) != expected or (field == "maxBFrames" and isinstance(header.get(field), bool))
           for field, expected in H264_ALL_INTRA_FIELDS.items()):
        raise ValueError("H.264 all-I Annex-B header declaration is incomplete or unsupported")
    return True


def _h264_annex_b_nal_types(data):
    """Return NAL types from one complete Annex-B access unit, rejecting malformed boundaries."""
    starts = []
    offset = 0
    while True:
        prefix_at = data.find(b"\x00\x00\x01", offset)
        if prefix_at < 0: break
        four_byte = prefix_at > 0 and data[prefix_at - 1] == 0
        starts.append((prefix_at - 1 if four_byte else prefix_at, 4 if four_byte else 3))
        offset = prefix_at + 3
    if not starts or any(data[:starts[0][0]]):
        raise ValueError("H.264 access unit must begin with an Annex-B start code")
    types = []
    for index, (start, prefix) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(data)
        nal_start = start + prefix
        if end - nal_start < 2 or data[nal_start] & 0x80 or not 0 < (data[nal_start] & 0x1f) < 24:
            raise ValueError("H.264 access unit contains an invalid NAL")
        types.append(data[nal_start] & 0x1f)
    return types


def validate_h264_access_unit(header, metadata, data):
    """Validate the supported self-contained IDR access-unit contract after reassembly."""
    if not h264_all_intra_declared(header):
        raise ValueError("H.264 GOP format has no supported all-I Annex-B declaration")
    validate_h264_chunk_metadata(metadata)
    types = _h264_annex_b_nal_types(data)
    if (not types or types[0] != 9 or types.count(9) != 1 or
            not {5, 7, 8}.issubset(types) or 1 in types or
            not (types.index(7) < types.index(8) < types.index(5))):
        raise ValueError("H.264 all-I access unit requires one leading AUD and ordered in-band SPS, PPS and IDR without inter slices")


def validate_h264_chunk_metadata(metadata):
    if metadata.get("codec") != "h264" or metadata.get("keyFrame") is not True:
        raise ValueError("H.264 all-I access unit must declare codec h264 and keyFrame true")
    if decimal(metadata.get("sourceDts"), "sourceDts") != decimal(metadata.get("sourcePts"), "sourcePts"):
        raise ValueError("H.264 all-I sourceDts must equal sourcePts")


# 녹화 계약 1.1.0: MMRP는 씬 상태 내용을 해석하지 않고 저장한다. 도메인별 형식은 Unity(생산자)가
# 정본 스키마와 자체 테스트로 소유한다. 여기서는 봉투(세션·ID·시각·순번)만 엄격히 검사하고, 씬 상태는
# 도메인 이름과 버전만, 등록 정보·매니페스트는 모르는 필드를 허용한다. 새 Unity 도메인이나 등록 정보
# 확장 때문에 MMRP 스키마를 갱신해야 하는 결합을 없앤다.
OPAQUE_SCENE_STATE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "scene-state.schema.json",
    "title": "Opaque scene state (MMRP envelope view, contract 1.1.0)",
    "type": "object",
    "required": ["schemaVersion", "domain"],
    "properties": {
        "schemaVersion": {"type": "string", "pattern": "^[0-9]+\\.[0-9]+\\.[0-9]+$"},
        "domain": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$"},
    },
}
LENIENT_RECORD_SCHEMAS = ("registry", "session-manifest")
# session.describe / clock.sync로 알리는 계약 버전과 기능. Unity는 이 목록에 있을 때만 1.1.0 필드
# (registry stateClocks, manifest interpretation)를 보낸다 — 구버전 MMRP는 모르는 필드를 거부하기 때문.
CONTRACT_VERSION = "1.1.0"
CAPABILITIES = ("opaque_scene_state", "registry_state_clocks", "manifest_interpretation")


def _allow_unknown_members(schema):
    """additionalProperties=false를 제거한 사본. 필수 필드·타입 검사는 유지한다."""
    if isinstance(schema, dict):
        return {key: _allow_unknown_members(value) for key, value in schema.items()
                if not (key == "additionalProperties" and value is False)}
    if isinstance(schema, list):
        return [_allow_unknown_members(value) for value in schema]
    return schema


def decimal(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]*", value) or int(value) > UINT64_MAX:
        raise ValueError(f"{field}: uint64 십진 문자열이 필요합니다.")
    return int(value)


def _uint64_fields(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key.endswith(("TimeNs", "Sequence", "Revision")) or key in ("uncertaintyNs", "loopIteration") or key in UNSIGNED_CLOCK_DIAGNOSTICS:
                decimal(child, key)
            elif key == "clockCorrectionNs":
                if (not isinstance(child, str) or not re.fullmatch(r"0|-?[1-9][0-9]*", child)
                        or not SIGNED_INT64_MIN <= int(child) <= SIGNED_INT64_MAX):
                    raise ValueError("clockCorrectionNs: signed int64 십진 문자열이 필요합니다.")
            _uint64_fields(child)
    elif isinstance(value, list):
        for child in value:
            _uint64_fields(child)


class RecordingProtocol:
    def __init__(self, session, schema_directory=None):
        import jsonschema
        from referencing import Registry, Resource
        self.session = session
        self.monitor = None
        self.validation_lock = threading.RLock()
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        self.schema_directory = Path(schema_directory or root / "Documentation" / "Recording" / "schemas")
        names = ("common", "timeline-state", "timeline-signal-state", "scene-state", "event", "snapshot", "registry", "session-manifest")
        store = {}
        for name in names:
            path = self.schema_directory / f"{name}.schema.json"
            schema = json.loads(path.read_text(encoding="utf-8"))
            if name == "scene-state":
                schema = OPAQUE_SCENE_STATE_SCHEMA
            elif name in LENIENT_RECORD_SCHEMAS:
                schema = _allow_unknown_members(schema)
            store[path.name] = schema
            store[path.as_uri()] = schema
        self.validators = {}
        registry = Registry(retrieve=self._deny_remote).with_resources(
            (uri, Resource.from_contents(schema)) for uri, schema in store.items())
        for kind, name in (("event", "event"), ("snapshot", "snapshot"), ("registry", "registry"), ("manifest", "session-manifest"), ("timeline", "timeline-state")):
            schema = store[f"{name}.schema.json"]
            # 임의 원격 $ref를 로드하지 않는다. 고정된 로컬 계약만 사용한다.
            self.validators[kind] = jsonschema.Draft202012Validator(schema, registry=registry)

    @staticmethod
    def _deny_remote(uri):
        raise ValueError("원격 recording schema는 사용할 수 없습니다: " + uri)

    def validate_producer_record(self, kind, payload):
        if kind not in KINDS or not isinstance(payload, dict):
            raise ValueError("kind와 object payload가 필요합니다.")
        if "recordSequence" in payload or "receivedAtSessionTimeNs" in payload:
            raise ValueError("recordSequence와 receivedAtSessionTimeNs는 MMRP가 부여합니다.")
        candidate = copy.deepcopy(payload)
        # Schema는 저장된 형태를 검증하므로 server-owned 필드만 검증용으로 정규화한다.
        if kind in ("event", "snapshot"):
            candidate["recordSequence"] = "0"
        if kind == "event":
            candidate["receivedAtSessionTimeNs"] = "0"
        # 계약 validation은 별도 lock으로 직렬화하며 native writer wait와는 독립이다.
        with self.validation_lock:
            self.validators[kind].validate(candidate)
        _uint64_fields(candidate)
        if kind == "event" and payload["eventType"] not in ("timeline.control.v1", "scene.state.v1"):
            raise ValueError("등록되지 않은 eventType입니다.")
        states = []
        if kind == "event" and payload["eventType"] == "timeline.control.v1":
            body = payload["payload"]
            if payload["phase"] == "commit":
                state = body["state"]
                if state["anchorSessionTimeNs"] != payload["logicalTimeNs"]:
                    raise ValueError("Timeline 앵커와 logicalTimeNs가 다릅니다.")
                states.append(state)
            elif payload["phase"] == "intent":
                states.append(body["desiredState"])
        elif kind == "snapshot":
            states.extend(target["state"] for target in payload["targets"] if target["stateType"] == "timeline.state.v1")
        for state in states:
            with self.validation_lock:
                self.validators["timeline"].validate(state)
            start = decimal(state["playRange"]["startTimelineTimeNs"], "range start")
            end = decimal(state["playRange"]["endTimelineTimeNs"], "range end")
            anchor = decimal(state["anchorTimelineTimeNs"], "Timeline anchor")
            if not start < end or not start <= anchor <= end:
                raise ValueError("Timeline 재생 범위 또는 앵커가 유효하지 않습니다.")

    def handle(self, request, expected_session_id=None, connection=None):
        if not isinstance(request, dict) or request.get("protocol") != PROTOCOL:
            raise ValueError("지원하지 않는 recording protocol입니다.")
        request_id = request.get("requestId")
        if not isinstance(request_id, str) or not request_id or len(request_id) > 256:
            raise ValueError("requestId 문자열이 필요합니다.")
        op = request.get("op")
        monitor_generation = self.monitor.generation() if self.monitor is not None else None
        received = json.loads(self.session.recording_describe_json())
        if self.monitor is not None:
            self.monitor.observe_session_id(received.get("sessionId"), monitor_generation)
        if op == "session.describe":
            result = dict(received, contractVersion=CONTRACT_VERSION, capabilities=list(CAPABILITIES))
        elif op == "clock.sync":
            source = request.get("clientTimeNs", request.get("sourceTimeNs"))
            decimal(source, "clientTimeNs")
            result = json.loads(self.session.recording_describe_json())
            result.update(clientTimeNs=source, sourceTimeNs=source,
                          serverReceivedSessionTimeNs=received["sessionTimeNs"],
                          serverSentSessionTimeNs=result["sessionTimeNs"],
                          contractVersion=CONTRACT_VERSION, capabilities=list(CAPABILITIES))
        elif op == "record.append":
            kind, payload = request.get("kind"), request.get("payload")
            # registry에는 sessionId 필드가 없으므로 연결의 협상된 session도 확인한다.
            declared = request.get("sessionId", expected_session_id)
            if kind == "registry" and declared is None:
                raise ValueError("registry 기록 전에 session.describe 또는 명시 sessionId가 필요합니다.")
            if declared is not None and declared != received["sessionId"]:
                raise ValueError("이전 세션의 recording 요청입니다. session.describe로 다시 협상하세요.")
            self.validate_producer_record(kind, payload)
            result = json.loads(self.session.append_recording_json(
                kind, json.dumps(payload, ensure_ascii=False, allow_nan=False), 5000, received["sessionId"]))
        elif op == "session.report_incomplete":
            declared = request.get("sessionId", expected_session_id)
            if declared != received["sessionId"]: raise ValueError("diagnostic session이 현재 Session과 다릅니다.")
            reason, producer = request.get("reason"), request.get("producerId")
            if not isinstance(reason, str) or not reason or len(reason.encode("utf-8")) > 8192: raise ValueError("reason 문자열이 필요합니다 (최대8192 UTF8 bytes).")
            if not isinstance(producer, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", producer): raise ValueError("producerId stable ID가 필요합니다.")
            result = json.loads(self.session.report_incomplete_json(json.dumps({"reason": reason, "producerId": producer}, ensure_ascii=False), 5000, declared))
        elif op == "record.status":
            record_id = request.get("recordId", request.get("eventId"))
            if not isinstance(record_id, str) or not record_id:
                raise ValueError("recordId 또는 eventId가 필요합니다.")
            result = json.loads(self.session.recording_record_status_json(record_id))
        elif op == "record.reconcile":
            session_id = request.get("sessionId", expected_session_id)
            ids = request.get("recordIds", [])
            if not isinstance(ids, list) or len(ids) > 4096 or any(not isinstance(item, str) or len(item) > 512 for item in ids):
                raise ValueError("recordIds는 최대4096개의 ID 문자열 배열입니다.")
            if session_id == received["sessionId"] and received["recording"]:
                result = json.loads(self.session.recording_reconcile_json(json.dumps({"sessionId": session_id, "recordIds": ids})))
            else:
                from recording_archive import reconcile_recording_archive
                result = reconcile_recording_archive(session_id, ids, self.recovery_directory())
        elif op in ("media.expect", "media.describe", "media.append_chunk", "media.end"):
            declared = request.get("sessionId", expected_session_id)
            if declared != received["sessionId"]:
                raise ValueError("media session이 현재 Session과 다릅니다.")
            metadata = request.get("metadata", request.get("payload"))
            if not isinstance(metadata, dict):
                raise ValueError("media metadata object가 필요합니다.")
            operation = {"media.expect": "expect", "media.describe": "header", "media.append_chunk": "chunk", "media.end": "end"}[op]
            metadata = copy.deepcopy(metadata)
            if operation in ("expect", "header"):
                metadata.setdefault("producerEpoch", str(metadata.get("generation", "1")))
            if operation == "header":
                metadata.setdefault("captureSource", metadata.get("sourceName", ""))
                if "timeBase" not in metadata and isinstance(metadata.get("sourceTimeBase"), dict):
                    metadata["timeBase"] = {"num": metadata["sourceTimeBase"].get("numerator"), "den": metadata["sourceTimeBase"].get("denominator")}
            if operation != "chunk" and "chunkId" not in metadata and isinstance(metadata.get("streamId"), str):
                metadata["chunkId"] = metadata["streamId"] + (":expect" if operation == "expect" else ":header" if operation == "header" else ":eos:" + str(metadata.get("throughSourceSequence", "0")))
            data = b""
            if operation == "chunk":
                encoded = request.get("dataBase64")
                if not isinstance(encoded, str):
                    raise ValueError("media dataBase64가 필요합니다.")
                data = base64.b64decode(encoded, validate=True)
            validate_media_metadata(operation, metadata, data)
            result = json.loads(self.session.append_media_json(operation, json.dumps(metadata, ensure_ascii=False, allow_nan=False), data, 5000, declared))
        else:
            raise ValueError("지원하지 않는 op입니다. 이 연결은 녹화 생명주기를 소유하지 않습니다.")
        response = {"ok": True, "protocol": PROTOCOL, "requestId": request_id, **result}
        if self.monitor is not None:
            self.monitor.observe_response(request, response, received.get("sessionId"), connection)
        return response

    def recovery_directory(self):
        descriptor = json.loads(self.session.recording_describe_json())
        explicit = os.environ.get("MMRP_RECORDING_BRIDGE_RECOVERY_DIRECTORY")
        if explicit:
            return Path(explicit)
        if descriptor.get("mrxPath"):
            return Path(descriptor["mrxPath"]).parent
        return Path(__file__).resolve().parent / "recordings"


def validate_media_metadata(operation, metadata, data=b""):
    _uint64_fields(metadata)
    for field in ("streamId", "chunkId"):
        if not isinstance(metadata.get(field), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", metadata[field]):
            raise ValueError("media stable ID가 필요합니다: " + field)
    if operation == "expect":
        for field in ("producerId", "producerEpoch", "bindingTargetId"):
            if not isinstance(metadata.get(field), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", metadata[field]):
                raise ValueError("media expectation stable ID가 필요합니다: " + field)
    elif operation == "header":
        for field in ("producerId", "producerEpoch", "bindingTargetId", "codec", "captureSource", "pixelFormat"):
            if not isinstance(metadata.get(field), str) or not metadata[field]:
                raise ValueError("media header 필드 누락: " + field)
        if metadata["codec"] not in ("h264", "mjpeg", "png", "jpeg", "raw_rgb24"):
            raise ValueError("지원되지 않은 RGB media codec")
        h264_all_intra_declared(metadata)
        for field in ("width", "height"):
            value = metadata.get(field)
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 16384:
                raise ValueError("media 크기 범위 오류")
        for value, fields in ((metadata.get("timeBase", {}), ("num", "den")),
                              (metadata.get("nominalFrameRate", {}), ("numerator", "denominator"))):
            if any(not isinstance(value.get(key), int) or isinstance(value.get(key), bool) or not 0 < value[key] <= 1000000000 for key in fields):
                raise ValueError("양의 media rational timeBase/FPS가 필요합니다.")
    elif operation == "chunk":
        for field in ("sourceSequence", "sessionTimeNs", "sourcePts", "sourceSteadyClockNs"):
            decimal(metadata.get(field), field)
        if not isinstance(metadata.get("keyFrame"), bool):
            raise ValueError("media keyFrame boolean이 필요합니다.")
        if not data or len(data) > 768 * 1024 or metadata.get("sha256") != hashlib.sha256(data).hexdigest():
            raise ValueError("media payload 크기/SHA256 오류")
        count, index = metadata.get("fragmentCount", 1), metadata.get("fragmentIndex", 0)
        if not isinstance(count, int) or not isinstance(index, int) or not 1 <= count <= 1024 or not 0 <= index < count:
            raise ValueError("media fragment 범위 오류")
        if count > 1:
            decimal(metadata.get("frameSequence"), "frameSequence")
        if metadata.get("codec") == "h264":
            validate_h264_chunk_metadata(metadata)
            if count == 1:
                validate_h264_access_unit({"codec": "h264", **H264_ALL_INTRA_FIELDS}, metadata, data)
    else:
        decimal(metadata.get("throughSourceSequence"), "throughSourceSequence")
        if not isinstance(metadata.get("complete"), bool):
            raise ValueError("media EOS complete boolean이 필요합니다.")


class _SequenceBitmap:
    """native recordSequence의 정확한 중복 검사용 압축 bitmap."""

    def __init__(self):
        self.blocks = {}
        self.count = 0

    def clear(self):
        self.blocks.clear()
        self.count = 0

    def contains(self, sequence):
        block, bit = divmod(sequence, 1024)
        return bool(self.blocks.get(block, 0) & (1 << bit))

    def add(self, sequence):
        block, bit = divmod(sequence, 1024)
        mask = 1 << bit
        previous = self.blocks.get(block, 0)
        if previous & mask:
            return False
        self.blocks[block] = previous | mask
        self.count += 1
        return True


class _BridgeMonitor:
    """TCP 접속과 native receipt를 분리해 세션 단위로 집계한다."""

    _MUTATION_KINDS = {"media.expect": "other", "media.describe": "other",
                       "media.append_chunk": "chunk", "media.end": "end"}

    def __init__(self):
        self.lock = threading.Lock()
        self.connections = set()
        self.producers = set()
        self.session_id = None
        self.session_generation = 0
        self.last_producer_at = None
        self.last_durable_at = None
        self.pending_sequences = {}
        self.durable_sequences = {kind: _SequenceBitmap() for kind in ("state", "chunk", "end", "other")}
        self.error_count = 0
        self.last_error = None

    def generation(self):
        with self.lock:
            return self.session_generation

    def observe_session_id(self, session_id, expected_generation=None):
        session_id = session_id or None
        with self.lock:
            if expected_generation is not None and expected_generation != self.session_generation:
                return False
            if session_id == self.session_id:
                return True
            self.session_id = session_id
            self.session_generation += 1
            self.producers.clear()
            self.last_producer_at = self.last_durable_at = None
            self.pending_sequences.clear()
            for sequences in self.durable_sequences.values():
                sequences.clear()
            self.error_count = 0
            self.last_error = None
            return True

    def opened(self, connection):
        with self.lock:
            self.connections.add(connection)

    def closed(self, connection):
        with self.lock:
            self.connections.discard(connection)
            self.producers.discard(connection)

    def clear_connections(self):
        with self.lock:
            self.connections.clear()
            self.producers.clear()

    def note_error(self, error, session_id=None):
        with self.lock:
            if isinstance(session_id, str) and session_id and session_id != self.session_id:
                return
            self.error_count += 1
            self.last_error = str(error)[:512]

    @staticmethod
    def _sequence(receipt):
        if not isinstance(receipt, dict):
            return None
        try:
            return decimal(receipt.get("recordSequence"), "recordSequence")
        except ValueError:
            return None

    def _receipt_locked(self, receipt, now, kind=None):
        sequence = self._sequence(receipt)
        if sequence is None:
            return
        kind = kind or self.pending_sequences.get(sequence)
        if kind is None:
            return
        if receipt.get("ok") is False:
            self.pending_sequences.pop(sequence, None)
            return
        level = receipt.get("ackLevel")
        if level == "durable":
            if self.durable_sequences[kind].add(sequence):
                # 기대/헤더/EOS만 저장한 상태를 실제 씬·영상 데이터 저장으로 표시하지 않는다.
                if kind in ("state", "chunk"):
                    self.last_durable_at = now
            self.pending_sequences.pop(sequence, None)
        elif level in ("received", "written") and not self.durable_sequences[kind].contains(sequence):
            self.pending_sequences.setdefault(sequence, kind)

    def observe_response(self, request, response, session_id, connection):
        op = request.get("op")
        if response.get("ok") is False:
            with self.lock:
                if (session_id or None) == self.session_id:
                    if op == "record.status":
                        self._receipt_locked(response, time.monotonic())
            self.note_error(response.get("error", "recording 요청 실패"), session_id or None)
            return
        now = time.monotonic()
        with self.lock:
            # 느린 이전 세션 응답이 새 세션 집계에 섞이지 않게 한다.
            if (session_id or None) != self.session_id:
                return
            if op == "record.append" or op in self._MUTATION_KINDS:
                if connection is not None and connection in self.connections:
                    self.producers.add(connection)
                self.last_producer_at = now
                kind = ("state" if request.get("kind") in ("event", "snapshot") else "other") if op == "record.append" else self._MUTATION_KINDS[op]
                self._receipt_locked(response, now, kind)
            elif op == "record.status":
                self._receipt_locked(response, now)
            elif op == "record.reconcile" and response.get("sessionId") == self.session_id:
                for receipt in response.get("records", ()):
                    self._receipt_locked(receipt, now)

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            return {
                "connections": len(self.connections),
                "producer_connections": len(self.producers),
                "last_producer_age_s": None if self.last_producer_at is None else max(0.0, now - self.last_producer_at),
                "last_durable_age_s": None if self.last_durable_at is None else max(0.0, now - self.last_durable_at),
                "durable_state_records": self.durable_sequences["state"].count,
                "durable_media_chunks": self.durable_sequences["chunk"].count,
                "durable_media_ends": self.durable_sequences["end"].count,
                "unconfirmed_acks": len(self.pending_sequences),
                "error_count": self.error_count,
                "last_error": self.last_error,
                "session_id": self.session_id,
            }


class _RecordingHandler(socketserver.BaseRequestHandler):
    def setup(self):
        with self.server.connections_lock:
            self.server.connections.add(self.request)
        self.server.monitor.opened(self.request)

    def finish(self):
        with self.server.connections_lock:
            self.server.connections.discard(self.request)
        self.server.monitor.closed(self.request)

    def handle(self):
        self.request.settimeout(self.server.idle_timeout)
        buffer = bytearray()
        negotiated_session = None
        while True:
            try:
                chunk = self.request.recv(16384)
            except (socket.timeout, OSError):
                return
            if not chunk:
                return
            buffer.extend(chunk)
            while b"\n" in buffer:
                raw, _, remainder = buffer.partition(b"\n")
                buffer = bytearray(remainder)
                request = None
                is_preview_request = False
                try:
                    if len(raw) > MAX_MESSAGE_BYTES:
                        raise ValueError("recording 메시지가 1 MiB를 초과합니다.")
                    request = json.loads(raw.decode("utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError("invalid JSON number")))
                    is_preview_request = isinstance(request, dict) and request.get("protocol") == "streamingle.preview.v1"
                    if is_preview_request:
                        # 녹화 listener를 명시적으로 광역 bind한 설치에서도 MRX 읽기는
                        # 현재 PC 및 같은 사설 on-link LAN에만 허용한다.
                        if not _private_on_link(self.client_address[0]):
                            raise ValueError("preview MRX 읽기는 같은 사설 LAN에서만 허용합니다.")
                        preview = self.server.preview_protocol
                        if preview is None:
                            raise ValueError("빠른 리플레이 연결이 준비되지 않았습니다.")
                        response = preview.handle(request)
                    else:
                        response = self.server.protocol.handle(request, negotiated_session, self.request)
                    if request.get("protocol") == PROTOCOL and request.get("op") in ("session.describe", "clock.sync"):
                        negotiated_session = response["sessionId"]
                except Exception as exc:
                    if not is_preview_request:
                        declared_session = request.get("sessionId") if isinstance(request, dict) else None
                        if declared_session is None and isinstance(request, dict):
                            payload = request.get("payload")
                            if isinstance(payload, dict):
                                declared_session = payload.get("sessionId")
                        self.server.monitor.note_error(exc, declared_session or negotiated_session)
                    response = {"ok": False, "protocol": ("streamingle.preview.v1" if is_preview_request else PROTOCOL),
                                "requestId": request.get("requestId") if isinstance(request, dict) else None,
                                "error": str(exc)[:2048]}
                try:
                    self.request.sendall(json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")
                except OSError:
                    return
            if len(buffer) > MAX_MESSAGE_BYTES:
                return


class _DiscoveryResponder:
    """작은 UDP LAN 탐색 응답기. MMRP 세션 정보나 파일 경로는 광고하지 않는다."""

    def __init__(self, bridge, port=DISCOVERY_PORT):
        self.bridge = bridge
        self.port = int(port)
        self.socket = self.thread = None
        self.stopping = threading.Event()

    def start(self):
        if self.socket is not None:
            return self.port
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            listener.bind(("0.0.0.0", self.port))
            listener.settimeout(0.2)
        except Exception:
            listener.close()
            raise
        self.socket = listener
        self.port = listener.getsockname()[1]
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._serve, args=(listener, self.stopping), daemon=True,
                                       name="Streamingle MMRP LAN discovery")
        self.thread.start()
        return self.port

    def _serve(self, listener, stopping):
        while not stopping.is_set():
            try:
                payload, peer = listener.recvfrom(512)
            except socket.timeout:
                continue
            except OSError as exc:
                # Windows UDP는 닫힌 requester의 ICMP를 10054, 512B 초과
                # datagram을 10040으로 recvfrom에서 전달한다. 둘 다 다음 검색을 막지 않는다.
                recoverable = (10054, 10040)
                if not stopping.is_set() and (getattr(exc, "winerror", None) in recoverable or
                                              getattr(exc, "errno", None) in recoverable):
                    continue
                return
            if not _private_on_link(peer[0]):
                continue
            try:
                request = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            if not isinstance(request, dict) or request.get("type") != DISCOVERY_REQUEST or \
                    type(request.get("protocolVersion")) is not int or \
                    request["protocolVersion"] != DISCOVERY_VERSION:
                continue
            if stopping.is_set():
                return
            response = {"type": DISCOVERY_RESPONSE, "protocolVersion": DISCOVERY_VERSION,
                        "bridgePort": self.bridge.address[1], "instanceId": INSTANCE_ID}
            try:
                listener.sendto(json.dumps(response, separators=(",", ":")).encode("utf-8"), peer)
            except OSError:
                if stopping.is_set():
                    return

    def stop(self):
        if self.socket is None:
            return
        self.stopping.set()
        self.socket.close()
        if self.thread is not None and self.thread.is_alive():
            self.thread.join(timeout=1.0)
        self.socket = self.thread = None


class _RecordingTcpServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False
    block_on_close = True

    def verify_request(self, request, client_address):
        if self.peer_filter is not None and not self.peer_filter(client_address[0]):
            return False
        return self.client_slots.acquire(blocking=False)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.client_slots.release()


class RecordingBridge:
    def __init__(self, session, bind="127.0.0.1", port=18743, idle_timeout=30.0,
                 schema_directory=None, automatic_lan=False, discovery_port=DISCOVERY_PORT):
        self.protocol = RecordingProtocol(session, schema_directory)
        self.monitor = _BridgeMonitor()
        self.protocol.monitor = self.monitor
        self.preview_protocol = None
        self.bind, self.port, self.idle_timeout = bind, int(port), float(idle_timeout)
        self.server = self.thread = None
        self.automatic_lan = bool(automatic_lan)
        self.discovery_port = int(discovery_port)
        self.discovery = None
        self.discovery_error = ""

    @property
    def address(self):
        return self.server.server_address if self.server is not None else (self.bind, self.port)

    def monitor_snapshot(self):
        """GUI 폴링용 상태. 접속 자체는 producer 연결로 취급하지 않는다."""
        descriptor = {}
        snapshot = self.monitor.snapshot()
        for _ in range(2):
            generation = self.monitor.generation()
            try:
                current = json.loads(self.protocol.session.recording_describe_json())
            except Exception as exc:
                self.monitor.note_error(exc)
                break
            if not self.monitor.observe_session_id(current.get("sessionId"), generation):
                continue
            snapshot = self.monitor.snapshot()
            if snapshot["session_id"] == (current.get("sessionId") or None):
                descriptor = current
                break
        # 연속 세션 전환 중이라면 오래된 descriptor 대신 빈 상태를 표시한다.
        if not descriptor:
            snapshot = self.monitor.snapshot()
        host, port = self.address
        snapshot.update(listening=self.server is not None,
                        address=f"[{host}]:{port}" if ":" in host else f"{host}:{port}",
                        discoveryPort=self.discovery.port if self.discovery is not None else None,
                        discoveryError=self.discovery_error,
                        sessionId=snapshot["session_id"],
                        recording=bool(descriptor.get("recording")),
                        closing=bool(descriptor.get("closing")),
                        mrx_path=descriptor.get("mrxPath", ""),
                        mrxPath=descriptor.get("mrxPath", ""))
        return snapshot

    def set_preview_protocol(self, preview_protocol):
        """녹화 계약과 분리된 read-only preview namespace를 같은 LAN listener에 연결."""
        self.preview_protocol = preview_protocol
        if self.server is not None:
            self.server.preview_protocol = preview_protocol

    def start(self):
        if self.server is not None:
            return self.address
        server = _RecordingTcpServer((self.bind, self.port), _RecordingHandler)
        server.protocol = self.protocol
        server.preview_protocol = self.preview_protocol
        server.idle_timeout = self.idle_timeout
        server.client_slots = threading.BoundedSemaphore(8)
        server.connections = set()
        server.connections_lock = threading.Lock()
        server.monitor = self.monitor
        server.peer_filter = _private_on_link if self.automatic_lan else None
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True,
                                       name="Streamingle recording bridge")
        self.thread.start()
        if self.automatic_lan:
            self.discovery_error = ""
            responder = _DiscoveryResponder(self, self.discovery_port)
            try:
                responder.start()
                self.discovery = responder
            except Exception as exc:
                responder.stop()
                self.discovery = None
                self.discovery_error = f"자동 LAN 검색 UDP {self.discovery_port} 시작 실패: {exc}"
        return self.address

    def stop(self):
        if self.discovery is not None:
            self.discovery.stop()
            self.discovery = None
        if self.server is None:
            return
        self.server.shutdown()
        with self.server.connections_lock:
            connections = list(self.server.connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        self.server.server_close()
        self.thread.join(timeout=2.0)
        self.server = self.thread = None
        self.monitor.clear_connections()


def from_environment(session):
    """기존 GUI Session에만 붙인다. 환경 설정이 없으면 network listener도 만들지 않는다."""
    if os.environ.get("MMRP_RECORDING_BRIDGE_ENABLED") != "1":
        return None
    bridge = RecordingBridge(session, os.environ.get("MMRP_RECORDING_BRIDGE_BIND", "127.0.0.1"),
                             int(os.environ.get("MMRP_RECORDING_BRIDGE_PORT", "18743")))
    bridge.start()
    return bridge


def start_gui_bridge(session):
    """GUI 기본은 private on-link LAN 자동 검색; 명시 0/1은 기존 운용 선택이다."""
    enabled = os.environ.get("MMRP_RECORDING_BRIDGE_ENABLED")
    if enabled == "0":
        return None
    if enabled == "1":
        return from_environment(session)
    if enabled not in (None, ""):
        raise ValueError("MMRP_RECORDING_BRIDGE_ENABLED 값은 0 또는 1이어야 합니다.")
    bridge = RecordingBridge(session, bind="0.0.0.0",
                             port=int(os.environ.get("MMRP_RECORDING_BRIDGE_PORT", "18743")),
                             automatic_lan=True)
    bridge.start()
    return bridge


def _record_json_text(wrapper_bytes):
    """top-level record 값의 원래 JSON 텍스트를 반환한다. 숫자/이스케이프 재직렬화 없음."""
    source = wrapper_bytes.decode("utf-8")
    decoder = json.JSONDecoder()
    index = 0

    def whitespace(position):
        while position < len(source) and source[position].isspace():
            position += 1
        return position

    index = whitespace(index)
    if source[index:index + 1] != "{":
        raise ValueError("MRX 상태 기록 wrapper는 object여야 합니다.")
    index += 1
    result, keys = None, set()
    while True:
        index = whitespace(index)
        if source[index:index + 1] == "}":
            break
        key, index = decoder.raw_decode(source, index)
        if not isinstance(key, str) or key in keys:
            raise ValueError("MRX wrapper key 중복 또는 타입 오류")
        keys.add(key)
        index = whitespace(index)
        if source[index:index + 1] != ":":
            raise ValueError("MRX wrapper key 구분자 오류")
        index = whitespace(index + 1)
        start = index
        _, index = decoder.raw_decode(source, index)
        if key == "record":
            result = source[start:index]
        index = whitespace(index)
        if source[index:index + 1] == ",":
            index += 1
        elif source[index:index + 1] != "}":
            raise ValueError("MRX wrapper 구분자 오류")
    if result is None:
        raise ValueError("MRX wrapper record 누락")
    # Session writer는 compact 한 줄 JSON을 저장한다. 외부 wrapper도 값 표기는 보존한다.
    if "\n" in result or "\r" in result:
        raise ValueError("MRX normalized record는 JSONL로 보존 가능한 한 줄이어야 합니다.")
    return result


def export_recording_jsonl(source_mrx, destination_jsonl):
    """native MRX의 알려진 계약 records를 byte-preserving plain JSONL로 신규 저장한다.

    미지원 트랙은 삭제/재작성하지 않고 진단 결과에 남긴다. 원본 MRX는 읽기만 한다.
    Unity Timeline import용이며 모션/오디오·전체 씬 변환기가 아니다.
    """
    import mocap_core
    from recording_archive import iter_raw_records
    source = Path(source_mrx).resolve()
    destination = Path(destination_jsonl).resolve()
    if source == destination or destination.exists():
        raise FileExistsError("원본 또는 기존 JSONL 목적지를 덮어쓰지 않습니다.")
    validator = RecordingProtocol(None)
    types = {1: "event", 2: "snapshot", 3: "registry", 4: "manifest"}
    lines, unknown, kinds, event_ids, sessions = [], [], set(), set(), set()
    previous_sequence = 0
    lifecycles = []
    for item in iter_raw_records(str(source)):
        if item["track"] < 3: continue
        if item["track"] == 3 and item["type"] == 5:
            wrapper = json.loads(item["payload"])
            sequence = decimal(wrapper["recordSequence"], "lifecycle recordSequence")
            if sequence <= previous_sequence: raise ValueError("MRX recordSequence는 고유한 증가 순서여야 합니다.")
            previous_sequence = sequence; lifecycles.append(wrapper["record"])
            continue
        expected_kind = types.get(item["type"]) if item["track"] == 3 else None
        if expected_kind is None:
            unknown.append({"track": item["track"], "type": item["type"], "stream": item["stream"],
                            "timestampNs": item["timestampNs"], "payloadSha256": hashlib.sha256(item["payload"]).hexdigest()})
            continue
        wrapper = json.loads(item["payload"].decode("utf-8"))
        if wrapper.get("kind") != expected_kind or not isinstance(wrapper.get("record"), dict):
            raise ValueError("MRX track3 type/kind/record 불일치")
        kind, record = wrapper["kind"], wrapper["record"]
        sequence = decimal(wrapper["recordSequence"], "wrapper recordSequence")
        if sequence <= previous_sequence:
            raise ValueError("MRX recordSequence는 고유한 증가 순서여야 합니다.")
        previous_sequence = sequence
        if kind in ("event", "snapshot") and record.get("recordSequence") != wrapper["recordSequence"]:
            raise ValueError("wrapper/record recordSequence 불일치")
        if record.get("sessionId", wrapper["sessionId"]) != wrapper["sessionId"]:
            raise ValueError("wrapper/record sessionId 불일치")
        if kind == "event":
            if record.get("receivedAtSessionTimeNs") != wrapper["receivedAtSessionTimeNs"]:
                raise ValueError("wrapper/record receipt time 불일치")
            if record["eventId"] in event_ids:
                raise ValueError("MRX eventId 중복")
            event_ids.add(record["eventId"])
        with validator.validation_lock:
            validator.validators[kind].validate(record)
        producer = copy.deepcopy(record)
        producer.pop("recordSequence", None)
        producer.pop("receivedAtSessionTimeNs", None)
        validator.validate_producer_record(kind, producer)
        lines.append(_record_json_text(item["payload"]).encode("utf-8") + b"\n")
        kinds.add(kind)
        sessions.add(wrapper["sessionId"])
    if len(sessions) > 1:
        raise ValueError("한 MRX에 여러 recording session이 있습니다.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".mmrp_jsonl_", suffix=".partial", dir=str(destination.parent))
    try:
        output = os.fdopen(fd, "wb")
        fd = None  # 이후 close는 파일 객체가 담당한다(fd 이중 close 방지).
        with output:
            output.writelines(lines)
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary, str(destination))
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        os.unlink(temporary)
    digest = hashlib.sha256()
    with source.open("rb") as original:
        for chunk in iter(lambda: original.read(1024 * 1024), b""):
            digest.update(chunk)
    missing = sorted(set(KINDS) - kinds)
    return {"sourceMrx": str(source), "sourceSha256": digest.hexdigest(), "destinationJsonl": str(destination),
            "exportedRecords": len(lines), "kinds": sorted(kinds), "missingKinds": missing,
            "unknownRecords": unknown, "sessionIds": sorted(sessions), "eventIds": sorted(event_ids),
            "lifecycles": lifecycles,
            "throughRecordSequence": str(previous_sequence),
            "warnings": (["필수 초기 상태/registry/manifest를 별도로 확인하세요: " + ", ".join(missing)] if missing else []) +
                        (["미지원 extension은 JSONL에 포함되지 않았으며 원본 MRX에 보존됩니다."] if unknown else [])}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="MRX 상태 기록을 Unity import용 plain JSONL로 복사합니다.")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--export", dest="source", metavar="INPUT_MRX")
    inputs.add_argument("--bundle", dest="bundle_source", metavar="INPUT_MRX")
    inputs.add_argument("--inspect", dest="inspect_source", metavar="INPUT_MRX")
    inputs.add_argument("--recover", dest="recover_source", metavar="INPUT_MRX")
    inputs.add_argument("--recover-journal", dest="journal_source", metavar="ORIGINAL_MRX")
    parser.add_argument("--journal", action="append", default=[], metavar="UNITY_JSONL")
    parser.add_argument("--video-spool", action="append", default=[], metavar="VIDEO_SQLITE")
    parser.add_argument("--output", metavar="OUTPUT_PATH")
    parser.add_argument("--analysis-only", action="store_true", help="Read state/audio and input bounds without expanding pose samples; not a replay bundle.")
    parser.add_argument("--sample-ranges", help="JSON array of indexed [startNs,endNs] input windows")
    parser.add_argument("--metadata-bundle", help="Verified analysis bundle to reuse")
    args = parser.parse_args(argv)
    if args.analysis_only and not args.bundle_source: parser.error("--analysis-only requires --bundle")
    if args.sample_ranges and (not args.bundle_source or args.analysis_only): parser.error("--sample-ranges requires a replay --bundle")
    if args.metadata_bundle and not args.sample_ranges: parser.error("--metadata-bundle requires --sample-ranges")
    try:
        from recording_archive import export_archive_bundle, inspect_archive
        if args.journal_source:
            from recording_recovery import recover_producer_journals
            result = recover_producer_journals(args.journal_source, args.journal, args.video_spool)
        elif args.inspect_source:
            result = inspect_archive(args.inspect_source, True)
        elif args.recover_source:
            import mocap_core
            repaired = mocap_core.repair_mrx_footer(args.recover_source)
            result = inspect_archive(args.recover_source, True)
            result["repaired"] = repaired
        elif args.bundle_source:
            if not args.output: raise ValueError("--bundle에는 --output 신규 directory가 필요합니다.")
            result = export_archive_bundle(args.bundle_source, args.output, analysis_only=args.analysis_only, sample_ranges=json.loads(args.sample_ranges) if args.sample_ranges else None, metadata_bundle=args.metadata_bundle)
            result = {"sourceMrx": result["sourceMrx"], "bundleDirectory": str(Path(args.output).resolve()),
                "sourceSha256": result["sourceSha256"], "incomplete": result["incomplete"], "sessionIds": result["sessionIds"],
                "mediaStreamCount": len(result["videoStreams"]), "metadataPath": str(Path(args.output).resolve() / "archive.json")}
        else:
            if not args.output: raise ValueError("--export에는 --output 신규 JSONL이 필요합니다.")
            result = export_recording_jsonl(args.source, args.output)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        parser.exit(1, "MRX JSONL export 실패: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
