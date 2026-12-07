"""MRX native 스트리밍 읽기/복구/Unity portable import bundle. 원본은 명시 recover 외 읽기만."""
from __future__ import annotations
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
import threading
from collections import OrderedDict
import mocap_core as mc
from mrx_clock import LATE_GUARD_NS, BodySampleCorrector, audio_placement, load_body_clock
from recording_bridge import h264_all_intra_declared, validate_h264_access_unit


MEDIA_FRAME_DIAGNOSTIC_FIELDS = (
    "sourceSequence", "senderFrameSequence", "sourceSteadyClockNs",
    "clockUncertaintyNs", "clockCorrectionNs", "clockSampleAgeNs",
    "clockSampleSourceSteadyClockNs", "clockRoundTripNs", "clockMonotonicAdjustmentNs",
)


def opus_duration_ns(blob):
    """Read a single Ogg Opus stream's final 48kHz granule minus pre-skip without decoding PCM."""
    offset, serial, pre_skip, last_granule = 0, None, None, None
    while offset < len(blob):
        if len(blob) - offset < 27 or blob[offset:offset + 4] != b"OggS" or blob[offset + 4] != 0:
            return None
        count = blob[offset + 26]
        header_end = offset + 27 + count
        if header_end > len(blob): return None
        end = header_end + sum(blob[offset + 27:header_end])
        if end > len(blob): return None
        page_serial = struct.unpack_from("<I", blob, offset + 14)[0]
        granule = struct.unpack_from("<Q", blob, offset + 6)[0]
        body = blob[header_end:end]
        if pre_skip is None:
            if len(body) < 19 or not body.startswith(b"OpusHead"): return None
            pre_skip = struct.unpack_from("<H", body, 10)[0]
            serial = page_serial
        if page_serial != serial: return None  # Do not invent a duration for a chained/multiplexed stream.
        if granule != 2**64 - 1: last_granule = granule
        offset = end
    return None if last_granule is None else max(0, last_granule - pre_skip) * 1_000_000_000 // 48000


_SHA_CACHE: "OrderedDict[tuple, str]" = OrderedDict()
_SHA_CACHE_LIMIT = 64
_SHA_CACHE_LOCK = threading.Lock()


def _stat_signature(value):
    return (value.st_ino, value.st_size, value.st_mtime_ns)


class SourceChangedError(RuntimeError):
    """해시 계산 중 원본 파일이 바뀌었다."""


def source_sha256(path, cancelled=lambda: False):
    """파일 SHA-256과 (ino, size, mtime_ns) 서명. 같은 서명이면 캐시를 재사용한다.

    큰 MRX의 플래그 편집/구간 내보내기마다 전체 파일을 다시 해시하지 않게 한다.
    계산 중 파일이 바뀌면 SourceChangedError.
    """
    key_path = os.path.normcase(os.path.abspath(str(path)))
    current = _stat_signature(os.stat(path))
    with _SHA_CACHE_LOCK:
        digest = _SHA_CACHE.get((key_path,) + current)
        if digest is not None:
            _SHA_CACHE.move_to_end((key_path,) + current)
            return digest, current
    hasher = hashlib.sha256()
    with open(path, "rb") as source:
        before = os.fstat(source.fileno())
        while chunk := source.read(8 * 1024 * 1024):
            if cancelled():
                raise InterruptedError("해시 계산을 취소했습니다.")
            hasher.update(chunk)
        after = os.fstat(source.fileno())
    if _stat_signature(before) != _stat_signature(after) or _stat_signature(after) != _stat_signature(os.stat(path)):
        raise SourceChangedError("해시 계산 중 원본 파일이 변경되었습니다.")
    digest = hasher.hexdigest()
    signature = _stat_signature(after)
    with _SHA_CACHE_LOCK:
        _SHA_CACHE[(key_path,) + signature] = digest
        while len(_SHA_CACHE) > _SHA_CACHE_LIMIT:
            _SHA_CACHE.popitem(last=False)
    return digest, signature


def diagnostic_identity(value):
    return tuple(json.dumps(value.get(field), sort_keys=True, ensure_ascii=False, separators=(",", ":")) for field in ("reason", "producerId", "streamId", "producerEpoch", "bindingTargetId"))


def _clock_snapshot(payload):
    """track 5 type 1 바디 클럭 스냅샷(JSON object). 해석할 수 없으면 None(unknown으로 보존)."""
    try:
        value = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def iter_raw_records(path, allow_truncated_tail=False):
    reader = mc.MrxRawReader(str(path), allow_truncated_tail)
    while True:
        records = reader.next()
        if not records:
            break
        for record in records:
            yield record


def _footer_summary(path):
    """읽기 전용 footer 조회(네이티브 mrx_file_info). 복구 표시와 미지의 summary 필드를 그대로 보존한다."""
    from mrx import read_footer
    footer = read_footer(path)
    if footer is None:
        return None
    value = footer[2]
    if not isinstance(value, dict): raise ValueError("MRX footer summary는 object여야 합니다.")
    return value


def inspect_archive(path, allow_truncated_tail=False, on_record=None):
    """한 번의 raw 순회로 아카이브 메타를 모은다. on_record(raw)는 모든 레코드에 대해
    호출되어 호출자가 같은 순회에서 추가 정보를 모을 수 있게 한다(파일 재순회 방지)."""
    reader = mc.MrxRawReader(str(path), allow_truncated_tail)
    result = {"sourceMrx": str(Path(path).resolve()), "header": json.loads(reader.header_json()),
              "hasFooter": reader.has_footer(), "sessionIds": [], "recordTypes": {}, "mediaHeaders": [], "mediaExpectations": [],
              "mediaEnds": [], "lifecycles": [], "diagnostics": [], "manifests": [], "throughRecordSequence": "0", "originMmrpTimeNs": "0"}
    sessions, sequences = set(), []
    first_input_time = None
    while True:
        records = reader.next()
        if not records:
            break
        for raw in records:
            if on_record is not None:
                on_record(raw)
            label = str(raw["track"]) + ":" + str(raw["type"])
            result["recordTypes"][label] = result["recordTypes"].get(label, 0) + 1
            if raw["track"] < 3 and raw["type"] != 0 and int(raw["timestampNs"]) > 0:
                input_time = int(raw["timestampNs"])
                first_input_time = input_time if first_input_time is None else min(first_input_time, input_time)
            if raw["track"] == 3 and raw["type"] in (1, 2, 3, 4, 5):
                wrapper = json.loads(raw["payload"])
                sessions.add(wrapper["sessionId"])
                sequences.append(int(wrapper["recordSequence"]))
                result["originMmrpTimeNs"] = wrapper.get("originMmrpTimeNs", str(int(raw["timestampNs"]) - int(wrapper["receivedAtSessionTimeNs"])))
                if wrapper["kind"] == "lifecycle": result["lifecycles"].append(wrapper["record"])
                if wrapper["kind"] == "diagnostic": result["diagnostics"].append(wrapper["record"])
                if wrapper["kind"] == "manifest": result["manifests"].append(wrapper["record"])
            elif raw["track"] == 4 and raw["type"] in (0, 1, 2, 4):
                if raw["type"] == 1:
                    payload = raw["payload"]
                    length = struct.unpack_from("<I", payload)[0]
                    metadata = json.loads(payload[4:4 + length])
                else:
                    metadata = json.loads(raw["payload"])
                    result["mediaExpectations" if raw["type"] == 4 else "mediaHeaders" if raw["type"] == 0 else "mediaEnds"].append(metadata)
                if "sessionId" in metadata: sessions.add(metadata["sessionId"])
                if "recordSequence" in metadata: sequences.append(int(metadata["recordSequence"]))
    result.update(sessionIds=sorted(sessions), throughRecordSequence=str(max(sequences, default=0)),
                  truncatedTail=reader.truncated_tail(), validPrefixBytes=str(reader.valid_end()))
    result["footer"] = _footer_summary(path) if result["hasFooter"] else None
    final_ends = {end["streamId"]: end for end in result["mediaEnds"]}
    final_manifest = result["manifests"][-1] if result["manifests"] else {}
    resolved = {diagnostic_identity(value) for value in final_manifest.get("diagnostics", []) if value.get("complete") is True and value.get("resolvedBy") == "producer_journal_recovery"}
    result["allDiagnostics"] = result["diagnostics"] + [value for manifest in result["manifests"] for value in manifest.get("diagnostics", [])]
    result["activeDiagnostics"] = [value for value in result["allDiagnostics"] if value.get("complete") is not True and diagnostic_identity(value) not in resolved]
    identity = lambda value: tuple(value.get(field) for field in ("producerId", "producerEpoch", "bindingTargetId"))
    described = {identity(value) for value in result["mediaHeaders"]}
    result["unresolvedMediaExpectations"] = [value for value in result["mediaExpectations"] if identity(value) not in described]
    # Old input-only MRX files predate recording lifecycles; a closed native footer is their completion gate.
    result["legacyInputOnly"] = not any(key.startswith(("3:", "4:")) for key in result["recordTypes"])
    if result["legacyInputOnly"] and first_input_time is not None:
        result["originMmrpTimeNs"] = str(first_input_time)
    lifecycle_missing = not result["legacyInputOnly"] and (not result["lifecycles"] or result["lifecycles"][-1].get("operation") != "end")
    result["bodyFormat"] = "cgstream" if int(result["header"].get("version", 4)) < 4 else "natnet"
    result["incomplete"] = bool(result["activeDiagnostics"] or result["unresolvedMediaExpectations"] or result["truncatedTail"] or (result["footer"] or {}).get("incomplete")) or not result["hasFooter"] or lifecycle_missing or any(not final_ends.get(header["streamId"], {}).get("complete", False) for header in result["mediaHeaders"])
    return result


# record.reconcile 은 원격 요청으로 들어온다. 매번 디렉터리의 MRX 수천 개를 전부 디코드하지 않도록
# 파일별 (ino, size, mtime_ns) 서명 → 포함 sessionId 집합 인덱스를 캐시하고, 요청 빈도를 제한한다.
_RECONCILE_INDEX = {}            # normcase(path) -> (signature, frozenset(sessionIds))
_RECONCILE_INDEX_LOCK = threading.Lock()
_RECONCILE_SCAN_LOCK = threading.Lock()
_RECONCILE_RATE = {"window_s": 10.0, "max_requests": 8}
_RECONCILE_HISTORY = {}          # normcase(directory) -> [monotonic times]


class ReconcileRateLimited(ValueError):
    """record.reconcile 요청이 허용 빈도를 넘었다."""


def _reconcile_rate_check(directory, now=None):
    import time as _time
    now = _time.monotonic() if now is None else now
    key = os.path.normcase(os.path.abspath(str(directory)))
    window, limit = float(_RECONCILE_RATE["window_s"]), int(_RECONCILE_RATE["max_requests"])
    with _RECONCILE_INDEX_LOCK:
        history = [t for t in _RECONCILE_HISTORY.get(key, []) if now - t < window]
        if len(history) >= limit:
            _RECONCILE_HISTORY[key] = history
            raise ReconcileRateLimited("record.reconcile 요청이 너무 잦습니다(%d회/%.0f초). 잠시 후 다시 시도하세요."
                                       % (limit, window))
        history.append(now)
        _RECONCILE_HISTORY[key] = history


def _reconcile_scan(path, session_id):
    """한 MRX를 한 번 순회해 요청 session의 receipt와 파일의 전체 sessionId 집합을 모은다."""
    receipts = {}
    sessions = set()
    matched, sequence, origin = False, 0, "0"
    for raw in iter_raw_records(path, True):
        if raw["track"] == 4 and raw["type"] in (0, 1, 2, 4):
            payload = raw["payload"]
            if raw["type"] == 1:
                length = struct.unpack_from("<I", payload)[0]; metadata = json.loads(payload[4:4 + length])
            else: metadata = json.loads(payload)
            if "sessionId" in metadata: sessions.add(metadata["sessionId"])
            if metadata.get("sessionId") != session_id: continue
            matched = True
            sequence = max(sequence, int(metadata.get("recordSequence", "0")))
            origin = metadata.get("originMmrpTimeNs", origin)
            if "chunkId" in metadata:
                key = "media:" + metadata["chunkId"]
                receipts[key] = {"ok": True, "recordId": key, "recordSequence": metadata["recordSequence"], "ackLevel": "durable", "record": metadata, "recovered": True}
            continue
        if raw["track"] != 3 or raw["type"] not in (1, 2, 3, 4, 5): continue
        wrapper = json.loads(raw["payload"])
        if "sessionId" in wrapper: sessions.add(wrapper["sessionId"])
        if wrapper.get("sessionId") != session_id: continue
        matched = True
        kind, record = wrapper["kind"], wrapper["record"]
        sequence = max(sequence, int(wrapper["recordSequence"]))
        origin = wrapper.get("originMmrpTimeNs", origin)
        field = {"event": "eventId", "snapshot": "snapshotId", "registry": "registryId", "manifest": "sessionId"}.get(kind)
        if field is None: continue
        key = kind + ":" + record[field]
        if kind == "registry": key += ":" + record["registryRevision"]
        if kind == "manifest": key += ":" + record.get("manifestRevision", "0")
        receipt = {"ok": True, "recordId": key, "recordSequence": wrapper["recordSequence"], "ackLevel": "durable", "record": record, "recovered": True}
        receipts[key] = receipt
        if kind == "event": receipts[record["eventId"]] = receipt
    return matched, receipts, sequence, origin, frozenset(sessions)


def reconcile_recording_archive(session_id, record_ids, directory):
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("reconcile sessionId가 필요합니다.")
    _reconcile_rate_check(directory)
    paths = sorted(Path(directory).glob("*.mrx"), key=lambda item: item.stat().st_mtime, reverse=True)
    if len(paths) > 4096:
        raise ValueError("recovery directory는4096개 MRX까지 지원합니다. 더 작은 directory를 지정하세요.")
    # 동시 원격 요청이 같은 디렉터리를 병렬로 전부 디코드하지 않게 직렬화한다.
    with _RECONCILE_SCAN_LOCK:
        for path in paths:
            key = os.path.normcase(str(path.resolve()))
            try:
                signature = _stat_signature(path.stat())
            except OSError:
                continue
            with _RECONCILE_INDEX_LOCK:
                cached = _RECONCILE_INDEX.get(key)
            if cached is not None and cached[0] == signature and session_id not in cached[1]:
                continue                       # 이 파일에는 해당 session이 없다(재디코드 불필요)
            try:
                matched, receipts, sequence, origin, sessions = _reconcile_scan(path, session_id)
            except (OSError, RuntimeError, ValueError, KeyError):
                continue
            try:
                if _stat_signature(path.stat()) == signature:
                    with _RECONCILE_INDEX_LOCK:
                        _RECONCILE_INDEX[key] = (signature, sessions)
                        if len(_RECONCILE_INDEX) > 8192:
                            _RECONCILE_INDEX.pop(next(iter(_RECONCILE_INDEX)))
            except OSError:
                pass
            if matched:
                # 신규 프로세스에서 읽힌 정상 prefix를 다시 실제 storage flush한 뒤 durable 응답.
                with path.open("r+b") as file:
                    file.flush(); os.fsync(file.fileno())
                return {"ok": True, "sessionId": session_id, "records": [receipts[key] for key in record_ids if key in receipts],
                        "missingRecordIds": [key for key in record_ids if key not in receipts], "recording": False, "recovered": True,
                        "sourceMrx": str(path.resolve()), "throughRecordSequence": str(sequence), "originMmrpTimeNs": origin,
                        "incomplete": inspect_archive(path, True)["incomplete"]}
    raise ValueError("reconciliation할 session MRX를 찾지 못했습니다.")


def _write_jsonl(path, items):
    with Path(path).open("w", encoding="utf-8", newline="\n") as file:
        for item in items:
            file.write(json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")


def export_archive_bundle(source, destination, recover=False, analysis_only=False, sample_ranges=None, metadata_bundle=None):
    """단일 MRX path에서 상태/모션/페이셜/음향/영상과 diagnostics를 portable bundle로 추출."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists(): raise FileExistsError("기존 bundle 목적지를 덮어쓰지 않습니다.")
    if recover: mc.repair_mrx_footer(str(source))
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".mmrp_bundle_", dir=destination.parent))
    try:
        if sample_ranges is not None:
            return _export_indexed_window(source, destination, temporary, sample_ranges, metadata_bundle)
        metadata = inspect_archive(source, True)
        origin = int(metadata["originMmrpTimeNs"])
        video = {}
        audio_info, audio_bytes = None, None
        clock_model = None
        first_input, last_input, last_body, input_interval = None, None, None, 1
        descriptors = {}
        def line(output, item):
            output.write(json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
        def media_stream(stream_id):
            if stream_id not in video:
                name = "video_" + str(len(video)) + ".chunks"
                video[stream_id] = {"header": {}, "index": [], "end": None, "fragments": {}, "offset": 0, "path": name,
                                    "decoderSupport": "unknown"}
            return video[stream_id]
        with (temporary / "records.jsonl").open("w", encoding="utf-8", newline="\n") as state_output, (temporary / "unknown.jsonl").open("w", encoding="utf-8", newline="\n") as unknown_output:
            for raw in iter_raw_records(source, True):
                track, typ, payload = raw["track"], raw["type"], raw["payload"]
                if track in (0, 1) and typ in (1, 2):
                    timestamp = int(raw["timestampNs"])
                    first_input = timestamp if first_input is None else min(first_input, timestamp)
                    last_input = timestamp if last_input is None else max(last_input, timestamp)
                    if track == 1:
                        if last_body is not None and timestamp > last_body: input_interval = timestamp - last_body
                        last_body = timestamp
                    key = "body" if track == 1 else "facial:" + str(raw["stream"])
                    descriptors[key] = {"track": "body" if track == 1 else "facial", "key": str(raw["stream"])}
                if track == 3 and typ in (1, 2, 3, 4, 5):
                    wrapper = json.loads(payload)
                    if wrapper["kind"] in ("event", "snapshot", "registry", "manifest"):
                        line(state_output, wrapper["record"])
                elif track == 2:
                    if typ == 0: audio_info = json.loads(payload)
                    elif typ == 2: audio_bytes = payload
                elif track == 4 and typ in (0, 1, 2, 3, 4):
                    if typ == 0:
                        header = json.loads(payload); stream = media_stream(header["streamId"])
                        stream["header"] = header
                        if header.get("codec") == "h264":
                            stream["decoderSupport"] = "h264_all_intra_annex_b" if h264_all_intra_declared(header) else "unsupported_gop"
                        elif header.get("codec") in ("mjpeg", "jpeg", "png", "raw_rgb24"):
                            stream["decoderSupport"] = "independent_frame"
                    elif typ == 1:
                        if len(payload) < 4: raise ValueError("잘린 media chunk")
                        length = struct.unpack_from("<I", payload)[0]
                        if length > len(payload) - 4: raise ValueError("잘린 media metadata")
                        header = json.loads(payload[4:4 + length]); chunk = payload[4 + length:]
                        if hashlib.sha256(chunk).hexdigest() != header["sha256"]: raise ValueError("media chunk SHA256 오류")
                        stream = media_stream(header["streamId"])
                        count, fragment = header.get("fragmentCount", 1), header.get("fragmentIndex", 0)
                        key = header.get("frameSequence", header["sourceSequence"])
                        fragments = stream["fragments"].setdefault(key, {})
                        if fragment in fragments: raise ValueError("중복 media fragment")
                        fragments[fragment] = (header, chunk)
                        if sum(len(value[1]) for value in fragments.values()) > 64 * 1024 * 1024: raise ValueError("media frame 64 MiB 제한")
                        if len(fragments) != count: continue
                        if set(fragments) != set(range(count)): raise ValueError("media fragment 순번 공백")
                        first = fragments[0][0]
                        if any(part[0].get("fragmentCount", 1) != count or part[0]["sessionTimeNs"] != first["sessionTimeNs"]
                               or part[0]["sourcePts"] != first["sourcePts"] or part[0].get("sourceDts") != first.get("sourceDts")
                               or part[0].get("codec") != first.get("codec") or part[0].get("keyFrame") != first.get("keyFrame")
                               for part in fragments.values()): raise ValueError("media fragment metadata 불일치")
                        frame = b"".join(fragments[part][1] for part in range(count))
                        if stream["decoderSupport"] == "h264_all_intra_annex_b":
                            validate_h264_access_unit(stream["header"], first, frame)
                        with (temporary / stream["path"]).open("ab") as output: output.write(frame)
                        frame_index = {"sessionTimeNs": first["sessionTimeNs"], "sourcePts": first["sourcePts"],
                            "frameSequence": first.get("frameSequence", first["sourceSequence"]), "keyFrame": first["keyFrame"],
                            "offset": str(stream["offset"]), "bytes": len(frame), "sha256": hashlib.sha256(frame).hexdigest()}
                        if "sourceDts" in first: frame_index["sourceDts"] = first["sourceDts"]
                        # These describe the original receive-time clock mapping. Editing a
                        # take does not recompute their precision or clock-sample freshness.
                        frame_index.update({field: first[field] for field in MEDIA_FRAME_DIAGNOSTIC_FIELDS if field in first})
                        stream["index"].append(frame_index)
                        stream["offset"] += len(frame); del stream["fragments"][key]
                    elif typ == 2:
                        end = json.loads(payload); media_stream(end["streamId"])["end"] = end
                elif track == 5 and typ == 1 and _clock_snapshot(payload) is not None:
                    clock_model = _clock_snapshot(payload)  # 누적 스냅샷: 마지막이 최신
                elif track >= 3:
                    line(unknown_output, {"track": track, "type": typ, "stream": raw["stream"], "timestampNs": raw["timestampNs"],
                        "sha256": hashlib.sha256(payload).hexdigest(), "dataBase64": base64.b64encode(payload).decode()})
        decoded = None if analysis_only else mc.MrxDecodedReader()
        if not analysis_only and not decoded.open(str(source)): raise ValueError("MRX decoded reader open 실패")
        first_sample, last_sample, last_interval, previous_body_time = None, None, 1, None
        previous_meta, parsed_meta = object(), None
        corrector = BodySampleCorrector(None if analysis_only else load_body_clock(source))
        try:
            with (temporary / "samples.jsonl").open("wb") as samples_output, (temporary / "samples.index.jsonl").open("w", encoding="utf-8", newline="\n") as samples_index:
                while not analysis_only:
                    records = corrector(decoded.next_samples())
                    if records is None: break
                    for raw in records:
                        timestamp, track, packet = int(raw["timestampNs"]), raw["track"], raw["data"]
                        item = {"sessionTimeNs": str(max(0, timestamp - origin)), "timestampNs": str(timestamp), "track": track,
                            "kind": raw["kind"], "key": raw["key"], "sourcePort": raw["sourcePort"], "dataBase64": base64.b64encode(packet).decode()}
                        if "arrivalTimestampNs" in raw: item["arrivalTimestampNs"] = raw["arrivalTimestampNs"]
                        if track == "body":
                            frame_meta = raw["metaJson"]
                            if frame_meta != previous_meta:
                                parsed_meta = json.loads(frame_meta) if frame_meta else {}
                                previous_meta = frame_meta
                            item["meta"] = parsed_meta
                            item["bodyFormat"] = metadata["bodyFormat"]
                            # Unity replays dataBase64 natively; decoded natnet/subjects/devices dicts were unused (~8x export time).
                            # CGStream remains losslessly available to an optional Vicon offline consumer.
                            if previous_body_time is not None and timestamp > previous_body_time:
                                last_interval = timestamp - previous_body_time
                            previous_body_time = timestamp
                        elif track == "facial":
                            try: item["packetAscii"] = bytes(packet).decode("ascii", errors="strict")
                            except UnicodeDecodeError: item["wireEncoding"] = "binary"
                        sample_time = int(item["sessionTimeNs"])
                        first_sample = sample_time if first_sample is None else min(first_sample, sample_time)
                        last_sample = sample_time if last_sample is None else max(last_sample, sample_time)
                        encoded = json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"
                        line(samples_index, {"track": track, "key": raw["key"], "sourcePort": raw["sourcePort"],
                            "sessionTimeNs": item["sessionTimeNs"], "offset": str(samples_output.tell()), "bytes": len(encoded)})
                        samples_output.write(encoded)
        finally:
            if decoded is not None: decoded.close()
        if analysis_only:
            first_sample = max(0, first_input - origin) if first_input is not None else None  # 분석 경계는 도착 시각(차이는 가드 이내)
            last_sample = max(0, last_input - origin) if last_input is not None else None
            last_interval = input_interval
            metadata["analysisOnly"] = True
            metadata["sampleStreamDescriptors"] = list(descriptors.values())
        metadata.update(recordsPath="records.jsonl", samplesPath="samples.jsonl", samplesIndexPath="samples.index.jsonl", unknownPath="unknown.jsonl", videoStreams=[],
                        firstSampleSessionTimeNs=str(first_sample or 0), lastSampleSessionTimeNs=str(last_sample or 0),
                        sampleEndSessionTimeNs=str((last_sample + last_interval) if last_sample is not None else 0))
        if clock_model is not None:
            metadata["clockModel"] = clock_model
        if corrector.describe() is not None:
            metadata["bodyClock"] = corrector.describe()
        if audio_info and audio_bytes:
            (temporary / "audio.ogg").write_bytes(audio_bytes)
            # 세션 시각과 길이는 MMRP WAV 내보내기와 같은 오디오 클럭(시작 시각·드리프트 ratio)을 따른다.
            duration = opus_duration_ns(audio_bytes)
            metadata["audio"] = dict({"path": "audio.ogg", "info": audio_info, "sha256": hashlib.sha256(audio_bytes).hexdigest()},
                                     **audio_placement(audio_info, origin, duration))
            if duration is not None:
                if metadata["legacyInputOnly"]:
                    metadata["sampleEndSessionTimeNs"] = str(max(int(metadata["sampleEndSessionTimeNs"]), int(metadata["audio"]["endSessionTimeNs"])))
        for stream_id, stream in video.items():
            (temporary / stream["path"]).touch(exist_ok=True)
            complete = not stream["fragments"] and bool(stream["end"] and stream["end"].get("complete"))
            metadata["videoStreams"].append({"streamId": stream_id, "path": stream["path"], "header": stream["header"],
                "index": sorted(stream["index"], key=lambda entry: int(entry["sessionTimeNs"])), "end": stream["end"], "complete": complete,
                "missingFragments": sorted(stream["fragments"]), "decoderSupport": stream["decoderSupport"]})
            if not complete: metadata["incomplete"] = True
        metadata["sourceSha256"] = source_sha256(source)[0]
        (temporary / "archive.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.rename(destination)
        return metadata
    except Exception:
        if temporary.resolve().parent == destination.parent and temporary.name.startswith(".mmrp_bundle_"):
            shutil.rmtree(temporary)
        raise


def _export_indexed_window(source, destination, temporary, ranges, metadata_bundle):
    """검증한 상태·음향 메타데이터를 재사용하고 footer 인덱스로 구간 포즈를 추출한다."""
    ranges = sorted((int(a), int(b)) for a, b in ranges)
    if not ranges or any(a < 0 or b <= a or b > 2**64-1 for a, b in ranges): raise ValueError("Invalid sample ranges")
    merged = []
    for a, b in ranges:
        if merged and a <= merged[-1][1]: merged[-1][1] = max(b, merged[-1][1])
        else: merged.append([a, b])
    if metadata_bundle is None:
        metadata_bundle = temporary / "analysis"
        export_archive_bundle(source, metadata_bundle, analysis_only=True)
    metadata_bundle = Path(metadata_bundle).resolve()
    metadata = json.loads((metadata_bundle / "archive.json").read_text(encoding="utf-8"))
    # 같은 파일(ino/size/mtime 동일)의 반복 구간 내보내기는 캐시된 해시를 쓴다.
    if metadata.get("sourceSha256") != source_sha256(source)[0]: raise ValueError("Metadata source hash mismatch")
    if not metadata.get("hasFooter"): raise ValueError("Indexed rendering requires a finalized MRX footer")
    paths = [metadata.get(k) for k in ("recordsPath", "unknownPath")]
    paths += [metadata.get("audio", {}).get("path")] + [v["path"] for v in metadata.get("videoStreams", [])]
    for rel in paths:
        if not rel: continue
        src = (metadata_bundle / rel).resolve(); dst = (temporary / rel).resolve()
        if not src.is_relative_to(metadata_bundle) or not dst.is_relative_to(temporary): raise ValueError("Invalid bundle path")
        dst.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(src, dst)
    origin = int(metadata["originMmrpTimeNs"])
    reader = mc.MrxDecodedReader()
    if not reader.open(str(source)): raise ValueError("MRX open failed")
    seen = set(); count = 0
    corrector = BodySampleCorrector(load_body_clock(source))
    try:
        with (temporary / "samples.jsonl").open("wb") as output, (temporary / "samples.index.jsonl").open("w", encoding="utf-8") as index:
            for start, end in merged:
                previous_meta, parsed_meta = object(), None
                for raw in _window_samples(reader, origin, start, end, metadata.get("sampleStreamDescriptors", []), corrector):
                    timestamp = int(raw["timestampNs"]); t = max(0, timestamp - origin)
                    identity = (raw["track"], str(raw["key"]), timestamp)
                    if identity in seen: continue
                    seen.add(identity)
                    packet = raw["data"]; track = raw["track"]
                    item = {"sessionTimeNs":str(t), "timestampNs":str(timestamp), "track":track, "kind":raw["kind"], "key":raw["key"], "sourcePort":raw["sourcePort"], "dataBase64":base64.b64encode(packet).decode()}
                    if "arrivalTimestampNs" in raw: item["arrivalTimestampNs"] = raw["arrivalTimestampNs"]
                    if track == "body":
                        frame_meta = raw["metaJson"]
                        if frame_meta != previous_meta:
                            parsed_meta = json.loads(frame_meta) if frame_meta else {}
                            previous_meta = frame_meta
                        item.update(meta=parsed_meta, bodyFormat=metadata["bodyFormat"])
                        # Unity replays dataBase64 natively; decoded natnet/subjects/devices dicts were unused (~8x export time).
                    elif track == "facial":
                        try: item["packetAscii"] = bytes(packet).decode("ascii", errors="strict")
                        except UnicodeDecodeError: item["wireEncoding"] = "binary"
                    encoded = json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"
                    index.write(json.dumps({"track":track,"key":raw["key"],"sourcePort":raw["sourcePort"],"sessionTimeNs":str(t),"offset":str(output.tell()),"bytes":len(encoded)})+"\n")
                    output.write(encoded); count += 1
    finally: reader.close()
    if corrector.describe() is not None: metadata["bodyClock"] = corrector.describe()
    metadata.update(analysisOnly=False, sampleWindowRanges=[[str(a),str(b)] for a,b in merged], inputReadPolicy="footer_indexed_window", extractedSampleCount=count, samplesPath="samples.jsonl", samplesIndexPath="samples.index.jsonl")
    (temporary / "archive.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    if (temporary / "analysis").exists(): shutil.rmtree(temporary / "analysis")
    temporary.rename(destination)
    return metadata


def _window_samples(reader, origin, start, end, descriptors, corrector=None):
    # 드문 입력·일시 중단 스트림도 구간 시작 직전의 마지막 샘플을 보존한다.
    # 경계 탐색만 확장하고 스트림별 직전 샘플 하나와 선택 구간 입력만 유지한다.
    stream_key = lambda r: "body" if r["track"] == "body" else r["track"] + ":" + str(r["key"])
    expected = {stream_key(d) for d in descriptors}
    previous, selected = {}, {}
    lookback = 1_000_000_000
    while True:
        lower = max(0, start - lookback)
        if reader.seek_samples(origin + lower):
            while True:
                records = reader.next_samples()
                if records is None: break
                if corrector is not None: corrector(records)
                reached = False
                # 보정 시각은 도착보다 최대 late guard만큼 이르므로 그만큼 더 읽는다.
                margin = 1_000_000_000 + (LATE_GUARD_NS if corrector is not None and corrector.clock is not None else 0)
                for raw in records:
                    t = max(0, int(raw["timestampNs"]) - origin)
                    if t > end + 1_000_000_000:
                        if t > end + margin: reached = True
                        continue
                    key = stream_key(raw)
                    if t <= start:
                        if key not in previous or int(previous[key]["timestampNs"]) < int(raw["timestampNs"]): previous[key] = raw
                    else: selected[(key, int(raw["timestampNs"]))] = raw
                if reached: break
        if expected.issubset(previous) or lower == 0: break
        lookback *= 2
    yield from sorted(list(previous.values()) + list(selected.values()), key=lambda r:int(r["timestampNs"]))
