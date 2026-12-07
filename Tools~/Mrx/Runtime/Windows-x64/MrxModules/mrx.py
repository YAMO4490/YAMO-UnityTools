#!/usr/bin/env python3
"""통합 컨테이너 (.mrx) — Python 측 얇은 래퍼. 포맷 구현은 mocap_core(cpp/mrx.hpp) 단일 구현이다.

레코드(블록 내, zstd/zlib 압축):
  [u64 ts][u8 track][u8 type][u8 dflag][u16 stream][u32 len][payload]
  track : 0=페이셜, 1=바디, 2=오디오(OGG/Opus), 3/4=녹화 extension
  type  : 0=메타, 1=quant, 2=raw
블록 인코딩/디코딩, footer 파싱, 오디오 블록 덧붙이기/읽기, 전체/스트리밍 디코드는 모두
네이티브가 한다. 여기에는 파일 트랜잭션(임시 복제·fsync·원자적 교체)과 footer summary JSON
갱신(json.dumps — 기존 파일과 바이트 동일한 summary 표기 유지)만 남는다.

순수 Python 레퍼런스 구현(옛 mrx.py 코덱/리더/writer)은 tests/reference_mrx.py로 옮겼다.
v≤3(Vicon 시절) Python writer/리더 계약은 legacy/mrx_v3.py.
"""
import json
import os
import shutil
import tempfile

import mocap_core as _mc

MRX_MAGIC = b"MRX1"
MRX_FOOT = b"MRXFOOT1"
TRACK_AUDIO = 2   # track 0=페이셜, 1=바디, 2=오디오(OGG/Opus 1블록). C++ 리더는 모르는 track은 무시.

# 오디오 헤더 JSON의 필수 키. extra 는 이 키를 덮어쓸 수 없다(선택 필드만 추가).
_AUDIO_HEADER_CORE = ("codec", "sr", "ch", "start_ts", "bytes")


def _value_error(exc):
    return ValueError(str(exc))


# ============================ 레코드 순회 / footer ============================

def iter_records(path, allow_truncated_tail=False):
    """모든 레코드를 (ts, track, type, stream, payload)로 블록 단위 스트리밍(델타 복원, 재구성 없음).

    footer 없는 파일의 손상 꼬리는 allow_truncated_tail=True일 때 조용히 멈춘다.
    """
    reader = _mc.MrxRawReader(str(path), bool(allow_truncated_tail))
    while True:
        records = reader.next_records()
        if not records:
            return
        yield from records


def read_footer(path):
    """footer 조회 -> (index_offset, [(max_ts, offset), ...], summary dict) | None(footer 없음).

    footer 구조가 파일 경계와 맞지 않으면 ValueError.
    """
    try:
        info = _mc.mrx_file_info(str(path))
    except RuntimeError as exc:
        raise _value_error(exc) from exc
    footer = info["footer"]
    if footer is None:
        return None
    summary = json.loads(footer["summary_json"].decode("utf-8"))
    return int(footer["index_offset"]), [tuple(b) for b in footer["blocks"]], summary


def read_header(path):
    """파일 헤더 JSON(dict)."""
    try:
        return json.loads(_mc.mrx_file_info(str(path))["header_json"])
    except RuntimeError as exc:
        raise _value_error(exc) from exc


def read_recording_records(path):
    """track>=3 원문 읽기. body/facial 재구성 없이 미지원 extension도 byte-exact 보존한다.

    손상/잘린 블록은 ValueError(부분 결과를 완전한 기록으로 오인하지 않도록).
    """
    try:
        return _mc.read_recording_records(str(path))
    except RuntimeError as exc:
        raise _value_error(exc) from exc


def require_editable_tracks(path):
    """현재 bake가 보존 못 하는 모든 track>=3에 대해 손실 쓰기를 먼저 거절한다."""
    if read_recording_records(path):
        raise ValueError("이 MRX에는 상태 기록/미지원 extension 트랙이 있습니다. 현재 trim/speed/bake는 보존하지 못하므로 차단합니다. 원본 복사 저장을 사용하세요.")


def copy_mrx_preserving_records(source, destination):
    """원본 전체 byte-preserving Save As. 기존 목적지와 원본을 덮어쓰지 않는다."""
    source, destination = os.path.abspath(source), os.path.abspath(destination)
    if os.path.normcase(source) == os.path.normcase(destination) or os.path.exists(destination):
        raise FileExistsError("원본 또는 기존 목적지를 덮어쓰지 않습니다.")
    directory = os.path.dirname(destination)
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".mmrp_copy_", suffix=".partial", dir=directory)
    try:
        # fdopen 성공 뒤에는 파일 객체가 fd를 소유한다. finally에서 같은 번호를 다시 닫으면
        # 다른 스레드가 그 사이 연 fd를 닫을 수 있으므로 소유권 이전을 기록한다.
        dst = os.fdopen(fd, "wb")
        fd = None
        with open(source, "rb") as src, dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        # 최종 경로를 원자적으로 신규 생성한다. 타 프로세스가 먼저 만든 파일도 덮어쓰지 않는다.
        os.link(temporary, destination)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        os.unlink(temporary)
    return destination


# ============================ 오디오 (track=2, OGG/Opus) ============================
# C++ Session 이 .mrx 를 라이브로 쓰고 footer 를 기록한다. 오디오는 Python 이 sounddevice 로
# 따로 캡처하므로, 녹화 종료 후 후처리로 합친다: footer 를 떼고 -> track=2 오디오 블록 1개
# (헤더 json + OGG/Opus blob) 추가 -> footer 재기록. 블록/footer 바이트는 네이티브가 만든다.

def _audio_header(sr, ch, start_ts, nbytes, extra=None):
    """track=2 헤더 JSON. extra(end_ts, clock_frames 등)는 선택 필드로만 병합한다."""
    header = {}
    for key, value in dict(extra or {}).items():
        if str(key) not in _AUDIO_HEADER_CORE:
            header[str(key)] = value
    header.update({"codec": "opus", "sr": int(sr), "ch": int(ch),
                   "start_ts": int(start_ts), "bytes": int(nbytes)})
    return header


def audio_clock_extra(info):
    """read_audio 헤더에서 필수 키를 뺀 선택 필드(end_ts, clock_frames 등)."""
    return {k: v for k, v in dict(info or {}).items() if k not in _AUDIO_HEADER_CORE}


def _append_audio_in_place(path, ogg_bytes, sr, ch, start_ts, extra=None):
    """임시 복제본에서만 호출하는 audio/footer 갱신 구현."""
    if not ogg_bytes:
        return False
    try:
        footer = read_footer(path)
    except ValueError:
        footer = None
    if footer is None:
        return False   # 비정상 종료(footer 없음) — 합치지 않고 사이드카 폴백
    _idx_off, _dirs, summary = footer
    header = json.dumps(_audio_header(sr, ch, start_ts, len(ogg_bytes), extra)).encode("utf-8")
    summary = dict(summary)
    summary["n_audio"] = 1
    summary["audio_start_ts"] = int(start_ts)
    summary["audio_bytes"] = len(ogg_bytes)
    if not _mc.mrx_append_audio_block(str(path), header, bytes(ogg_bytes), int(start_ts), json.dumps(summary)):
        return False
    with open(path, "r+b") as f:
        os.fsync(f.fileno())
    return True


def append_audio_in_place(path, ogg_bytes, sr, ch, start_ts, extra=None):
    """아직 공개하지 않은 임시 MRX(예: 베이크 .partial)에 복제 없이 오디오/footer를 덧붙인다.

    공개된 테이크에는 쓰지 말 것 — 중간 실패 시 footer가 잘린다. 그런 경우 append_audio 사용.
    """
    return _append_audio_in_place(path, ogg_bytes, sr, ch, start_ts, extra)


def _cancelled(cancel):
    return (cancel() if callable(cancel) else
            cancel.is_set() if hasattr(cancel, "is_set") else False)


def append_audio(path, ogg_bytes, sr, ch, start_ts, cancel=None, extra=None):
    """클린 MRX에 오디오를 트랜잭션 방식으로 합친다.

    기존 파일의 footer를 제자리에서 먼저 지우지 않고 같은 디렉터리 복제본을
    완성·flush한 뒤 ``os.replace``한다. 디스크 부족/프로세스 종료 시 기존 모션
    테이크 또는 완성된 새 테이크 중 하나가 항상 남는다.
    """
    if not ogg_bytes:
        return False
    source = os.path.abspath(path)
    directory = os.path.dirname(source)
    fd, temp_path = tempfile.mkstemp(prefix=".mmrp_audio_", suffix=".mrx.partial", dir=directory)
    os.close(fd)
    try:
        with open(source, "rb") as src, open(temp_path, "wb") as dst:
            while True:
                if _cancelled(cancel):
                    raise InterruptedError("MRX 오디오 병합 취소")
                chunk = src.read(8 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
            dst.flush()
            # 최종 오디오/footer 갱신 뒤 _append_audio_in_place가 전체 파일을 fsync한다.
        try:
            shutil.copystat(source, temp_path)
        except OSError:
            pass
        if not _append_audio_in_place(temp_path, ogg_bytes, sr, ch, start_ts, extra):
            return False
        if _cancelled(cancel):
            raise InterruptedError("MRX 오디오 병합 취소")
        os.replace(temp_path, source)
        temp_path = ""
        return True
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass


def read_audio(path, with_blob=True):
    """.mrx 내장 오디오 -> (info, ogg_bytes). 없으면 None.
    info = {codec, sr, ch, start_ts, bytes, ...}. with_blob=False 면 ogg_bytes=None(헤더만, 빠름).
    footer 인덱스로 오디오 블록을 바로 찾고(즉시), 실패 시 블록 단위 스캔 폴백(전체 적재 X)."""
    try:
        found = _mc.mrx_read_audio(str(path), bool(with_blob))
    except RuntimeError as exc:
        raise _value_error(exc) from exc
    if found is None:
        return None
    header, blob = found
    try:
        info = json.loads(header.decode("utf-8"))
    except ValueError:
        return None
    return info, (bytes(blob) if with_blob and blob is not None else None)


def has_audio(path):
    """푸터 요약만 읽어 내장 오디오 유무 판정 — 블록 복호 없이 빠름(브라우저 표시용)."""
    try:
        footer = read_footer(path)
        return bool(footer and footer[2].get("n_audio"))
    except Exception:
        return False


# ============================ 테스트/도구 호환 훅 ============================
# 옛 mrx.py의 비공개 코덱 이름(_decode_block_v3, _read_header, _REC ...)은 순수 Python 레퍼런스
# (tests/reference_mrx.py)로 옮겼다. 교차검증 테스트/soak 도구가 기존 이름으로 접근할 때만
# 지연 로드한다 — 런타임 경로는 쓰지 않으며, 레퍼런스가 없는 배포본에서는 AttributeError.
_REFERENCE_NAMES = frozenset({
    "_REC", "_RECSZ", "_read_header", "_write_header", "_read_footer", "_write_footer",
    "_encode_block_v3", "_decode_block_v3", "_decode_block_flat", "_mode2_item_bytes",
    "compress", "decompress",
})


def __getattr__(name):
    if name in _REFERENCE_NAMES:
        try:
            from tests import reference_mrx
        except ImportError as exc:
            raise AttributeError(name) from exc
        return getattr(reference_mrx, name)
    raise AttributeError("module 'mrx' has no attribute %r" % name)
