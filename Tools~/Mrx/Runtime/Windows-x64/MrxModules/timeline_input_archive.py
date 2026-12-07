"""Read-only Timeline input projection. Never deserialize Unity state or recorded video."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import mocap_core as mc
from mrx_clock import BodySampleCorrector, audio_placement, load_body_clock
from recording_archive import iter_raw_records, _footer_summary, opus_duration_ns


def export_archive_bundle(source, destination, analysis_only=False, sample_ranges=None, metadata_bundle=None):
    if sample_ranges is not None or metadata_bundle:
        raise ValueError("Timeline input projection does not reuse scene-replay bundles")
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists():
        raise FileExistsError("Input bundle already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".timeline_inputs_", dir=destination.parent))
    decoded = None
    try:
        reader = mc.MrxRawReader(str(source), True)
        header = json.loads(reader.header_json())
        origin, session, first_raw = None, None, None
        first, last, interval, previous_body = None, None, 1, None
        audio_info, audio_bytes, descriptors = None, None, {}
        # Raw batches are bounded by the native reader. State/video payloads are discarded,
        # not parsed, extracted, hash-validated or resolved into Unity asset references.
        def raw_records():
            while True:
                batch = reader.next()
                if not batch: break
                yield from batch
        for raw in raw_records():
            track, typ = raw["track"], raw["type"]
            if track == 3 and typ == 5:  # Lifecycle supplies the shared session clock only.
                wrapper = json.loads(raw["payload"])
                if origin is None:
                    origin = int(wrapper["originMmrpTimeNs"])
                    session = wrapper["sessionId"]
            elif track == 2:
                if typ == 0: audio_info = json.loads(raw["payload"])
                elif typ == 2: audio_bytes = raw["payload"]
            if track < 3 and typ != 0 and int(raw["timestampNs"]) > 0:
                timestamp = int(raw["timestampNs"])
                first_raw = timestamp if first_raw is None else min(first_raw, timestamp)
            if track in (0, 1) and typ in (1, 2):
                timestamp = int(raw["timestampNs"])
                first = timestamp if first is None else min(first, timestamp)
                last = timestamp if last is None else max(last, timestamp)
                if track == 1:
                    if previous_body is not None and timestamp > previous_body: interval = timestamp - previous_body
                    previous_body = timestamp
                key = "body" if track == 1 else "facial:" + str(raw["stream"])
                descriptors[key] = {"track": "body" if track == 1 else "facial", "key": str(raw["stream"])}
        origin = origin if origin is not None else first_raw or 0
        footer = _footer_summary(source) if reader.has_footer() else None
        metadata = {"sourceMrx": str(source), "header": header, "hasFooter": reader.has_footer(),
                    "originMmrpTimeNs": str(origin), "sessionIds": [session] if session else [],
                    "bodyFormat": "cgstream" if int(header.get("version", 4)) < 4 else "natnet",
                    "inputTracksOnly": True, "projectionVersion": "1.0.0", "analysisOnly": analysis_only,
                    "incomplete": not reader.has_footer() or reader.truncated_tail() or bool((footer or {}).get("incomplete")),
                    "recordsPath": "records.jsonl", "samplesPath": "samples.jsonl",
                    "samplesIndexPath": "samples.index.jsonl", "unknownPath": "unknown.jsonl",
                    "videoStreams": [], "sampleStreamDescriptors": list(descriptors.values()),
                    "firstSampleSessionTimeNs": str(max(0, (first or origin) - origin)),
                    "sampleEndSessionTimeNs": str(max(0, (last + interval if last is not None else origin) - origin))}
        for name in ("records.jsonl", "unknown.jsonl"): (temporary / name).touch()
        def line(file, value):
            file.write(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
        previous_meta, parsed_meta = object(), None
        # Body samples use MMRP's recorded clock model (offline guards), like MMRP edit/export.
        # Analysis-only bounds above stay on arrival times; the difference is within the guards.
        corrector = BodySampleCorrector(None if analysis_only else load_body_clock(source))
        if not analysis_only:
            decoded = mc.MrxDecodedReader()
            if not decoded.open(str(source)): raise ValueError("MRX decoded reader open failed")
        with (temporary / "samples.jsonl").open("wb") as samples, (temporary / "samples.index.jsonl").open("w", encoding="utf-8", newline="\n") as index:
            while not analysis_only:
                batch = corrector(decoded.next_samples())
                if batch is None: break
                for raw in batch:
                    timestamp, packet, track = int(raw["timestampNs"]), raw["data"], raw["track"]
                    item = {"sessionTimeNs": str(max(0, timestamp - origin)), "timestampNs": str(timestamp),
                            "track": track, "kind": raw["kind"], "key": raw["key"], "sourcePort": raw["sourcePort"],
                            "dataBase64": base64.b64encode(packet).decode()}
                    if "arrivalTimestampNs" in raw: item["arrivalTimestampNs"] = raw["arrivalTimestampNs"]
                    if track == "body":
                        frame_meta = raw["metaJson"]
                        if frame_meta != previous_meta:
                            parsed_meta = json.loads(frame_meta) if frame_meta else {}
                            previous_meta = frame_meta
                        item.update(meta=parsed_meta, bodyFormat=metadata["bodyFormat"])
                        # Body is replayed from dataBase64; decoded natnet/subjects/devices dicts are not consumed (~8x cost).
                    elif track == "facial":
                        try: item["packetAscii"] = bytes(packet).decode("ascii", errors="strict")
                        except UnicodeDecodeError: item["wireEncoding"] = "binary"
                    else: continue
                    encoded = (json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
                    line(index, {"track": track, "key": raw["key"], "sourcePort": raw["sourcePort"],
                                 "sessionTimeNs": item["sessionTimeNs"], "offset": str(samples.tell()), "bytes": len(encoded)})
                    samples.write(encoded)
        if corrector.describe() is not None: metadata["bodyClock"] = corrector.describe()
        if audio_info and audio_bytes:
            (temporary / "audio.ogg").write_bytes(audio_bytes)
            duration = opus_duration_ns(audio_bytes)
            metadata["audio"] = dict({"path": "audio.ogg", "info": audio_info, "sha256": hashlib.sha256(audio_bytes).hexdigest()},
                                     **audio_placement(audio_info, origin, duration))
            start = int(metadata["audio"]["sessionTimeNs"])
            if duration is not None:
                duration = int(metadata["audio"]["durationNs"])  # session time (drift-corrected)
                metadata["sampleEndSessionTimeNs"] = str(max(int(metadata["sampleEndSessionTimeNs"]), start + duration))
                metadata["firstSampleSessionTimeNs"] = str(min(int(metadata["firstSampleSessionTimeNs"]), start) if first is not None else start)
        digest = hashlib.sha256()
        with source.open("rb") as file:
            for chunk in iter(lambda: file.read(1048576), b""): digest.update(chunk)
        metadata["sourceSha256"] = digest.hexdigest()
        (temporary / "archive.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        if decoded is not None: decoded.close(); decoded = None
        temporary.rename(destination)
        return metadata
    finally:
        if decoded is not None: decoded.close()
        if temporary.exists(): shutil.rmtree(temporary)
