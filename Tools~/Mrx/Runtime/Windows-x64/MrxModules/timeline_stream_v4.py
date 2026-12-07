"""Persistent footer-indexed MRX inputs. No full-take pose expansion or PCM decode."""
import base64
import hashlib
import json
import struct
from pathlib import Path
import shutil
import tempfile
import uuid
import mocap_core as mc
from mrx_clock import BodySampleCorrector, audio_placement, load_body_clock
from recording_archive import _footer_summary, opus_duration_ns
from mrx import read_audio, read_footer, MRX_MAGIC
from mrx_audio_map import create_audio_map

_streams = {}


def export_archive_bundle(source, destination, analysis_only=False, **kwargs):
    if not analysis_only:
        from timeline_input_archive import export_archive_bundle as legacy
        return legacy(source, destination, analysis_only=False, **kwargs)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    stream = TimelineStream(source, str(destination.parent), True)
    try:
        metadata = dict(stream.metadata)
        metadata.update(analysisOnly=True, recordsPath="records.jsonl", samplesPath="samples.jsonl")
        (stream.directory / "records.jsonl").write_text("", encoding="utf-8")
        (stream.directory / "samples.jsonl").write_text("", encoding="utf-8")
        (stream.directory / "archive.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        stream.reader.close()
        stream.reader = None
        stream.directory.rename(destination)
        return str(destination)
    finally: stream.close()


class TimelineStream:
    def __init__(self, source, cache, include_audio=True, expected_sha=None):
        self.source = Path(source).resolve()
        footer = _footer_summary(self.source)
        if footer is None:
            raise ValueError("Indexed MRX playback requires a finalized footer; finish or repair the take first")
        self.directory = Path(tempfile.mkdtemp(prefix="indexed-inputs-", dir=cache))
        self.reader = None
        self.meta_cache = None
        try:
            raw = mc.MrxRawReader(str(self.source), False)
            header = json.loads(raw.header_json())
            origin, session = int(footer.get("first_ts", 0)), None
            # The authoritative start lifecycle is at the beginning. Read only its
            # bounded prefix, never walk through every body/facial block to find it.
            found = not int(footer.get("n_recording", 0))
            prefix_blocks = 0
            while not found and prefix_blocks < 32:
                batch = raw.next()
                if not batch: break
                prefix_blocks += 1
                for record in batch:
                    if record["track"] == 3 and record["type"] == 5:
                        wrapper = json.loads(record["payload"])
                        origin, session = int(wrapper["originMmrpTimeNs"]), wrapper["sessionId"]
                        found = True
                        break
            if not found:
                raise ValueError("MRX start lifecycle is outside its bounded prefix; indexed playback cannot infer its recording clock")
            digest = hashlib.sha256()
            with self.source.open("rb") as file:
                for chunk in iter(lambda: file.read(1024 * 1024), b""): digest.update(chunk)
            sha = digest.hexdigest()
            if expected_sha and sha != expected_sha:
                raise ValueError("MRX source differs from its take asset; refresh metadata first")
            # Body samples use MMRP's recorded clock model (offline guards), like MMRP edit/export.
            self.clock = load_body_clock(self.source)
            self.correct = BodySampleCorrector(self.clock)
            indexed = mc.MrxIndexedReader()
            if not indexed.open(str(self.source)): raise ValueError("MRX index open failed")
            try:
                first_abs = indexed.first_ts()
                first_body = indexed.body_frame_at_ns(first_abs) if indexed.n_body() else None
                first_facial = indexed.facial_at_ns(first_abs) if indexed.n_facial() else []
                descriptors = []
                times = []
                if first_body and first_body.get("ok"):
                    first_ts = self.clock.map(first_body["ts"], first_body["key"])[0] if self.clock else int(first_body["ts"])
                    time = max(0, first_ts - origin)
                    descriptors.append({"track": "body", "key": "body", "firstSessionTimeNs": str(time)})
                    times.append(time)
                for item in first_facial:
                    time = max(0, int(item[3]) - origin)
                    descriptors.append({"track": "facial", "key": str(item[0]), "sourcePort": item[1], "firstSessionTimeNs": str(time)})
                    times.append(time)
                end = max(0, first_abs + int(footer.get("dur_ns", 0)) - origin) + 1
                last_sample = first_abs
                models = []
                if first_body and first_body.get("meta_json"): models.append(json.loads(first_body["meta_json"]))
                directory = read_footer(self.source)[1]
                with self.source.open("rb") as file:
                    file.seek(len(MRX_MAGIC))
                    beginning = len(MRX_MAGIC) + 4 + struct.unpack("<I", file.read(4))[0]  # magic + header JSON
                self.block_times = [item[0] for item in directory]
                self.input_block_count = len(directory) - (1 if footer.get("n_audio") == 1 and footer.get("audio_bytes") else 0)
                # The appended audio timestamp may precede the final motion timestamp.
                # Stop by physical block count so EOF never decompresses the giant audio record.
                tail_reader = mc.MrxDecodedReader()
                if not tail_reader.open(str(self.source)): raise ValueError("MRX tail index open failed")
                try:
                    lower = max(first_abs, first_abs + int(footer.get("dur_ns", 0)) - 2000000000)
                    tail_reader.seek_samples(lower)
                    block = self._seek_block(lower)
                    tail_times = {}
                    tail_correct = BodySampleCorrector(self.clock)
                    while block < self.input_block_count:
                        batch = tail_correct(tail_reader.next_samples())
                        block += 1
                        if batch is None: break
                        for sample in batch:
                            key = "body" if sample["track"] == "body" else "facial:" + str(sample["key"])
                            values = tail_times.setdefault(key, [])
                            values.append(int(sample["timestampNs"]))
                            tail_times[key] = sorted(set(values))[-2:]
                    for values in tail_times.values():
                        last_sample = max(last_sample, values[-1])
                        interval = values[-1] - values[-2] if len(values) > 1 else 1
                        end = max(end, max(0, values[-1] + interval - origin))
                finally: tail_reader.close()
                for block in footer.get("tmpl_blocks", []):
                    if block >= len(directory): raise ValueError("MODELDEF footer index is invalid")
                    with self.source.open("rb") as file:
                        prefix = file.read(beginning)
                        file.seek(directory[block][1])
                        block_header = file.read(8)
                        count, compressed_size = struct.unpack("<II", block_header)
                        payload = file.read(compressed_size)
                    scratch = self.directory / "model-block.mrx"
                    scratch.write_bytes(prefix + block_header + payload)
                    raw_models = mc.MrxRawReader(str(scratch), False)
                    try: model_records = raw_models.next()
                    finally: del raw_models
                    for record in model_records:
                        if record["track"] != 1 or record["type"] != 0 or int(header.get("version", 1)) < 4: continue
                        payload = record["payload"]
                        length = struct.unpack_from("<I", payload)[0]
                        model = json.loads(payload[4:4 + length])
                        if model not in models: models.append(model)
                    scratch.unlink()
                # Register streams that start after the first frame using only schema neighborhoods.
                face_reader = mc.MrxFacialReader()
                if footer.get("fac_schema_blocks") and not face_reader.open(str(self.source)):
                    raise ValueError("MRX facial schema index open failed")
                try:
                    for block in footer.get("fac_schema_blocks", []):
                        if block >= len(directory): raise ValueError("Facial schema footer index is invalid")
                        upper = directory[block][0]
                        lower = max(first_abs, (directory[block - 1][0] if block else first_abs) - 1000000000)
                        face_reader.seek_samples(lower)
                        block_cursor = self._seek_block(lower)
                        while True:
                            if block_cursor >= self.input_block_count: break
                            batch = face_reader.next()
                            block_cursor += 1
                            if batch is None: break
                            reached = False
                            for timestamp, key, port, data in batch:
                                if int(timestamp) > upper: reached = True; continue
                                if not any(d["track"] == "facial" and d["key"] == str(key) for d in descriptors):
                                    time = max(0, int(timestamp) - origin)
                                    descriptors.append({"track": "facial", "key": str(key), "sourcePort": port, "firstSessionTimeNs": str(time)})
                                    times.append(time)
                            if reached: break
                finally: face_reader.close()
            finally: indexed.close()
            self.origin = origin
            self.input_end_abs = first_abs + int(footer.get("dur_ns", 0))
            self.metadata = {"sourceMrx": str(self.source), "header": header, "hasFooter": True,
                             "originMmrpTimeNs": str(origin), "sessionIds": [session] if session else [],
                             "bodyFormat": "cgstream" if int(header.get("version", 4)) < 4 else "natnet",
                             "inputTracksOnly": True, "projectionVersion": "1.0.0", "analysisOnly": False,
                             "inputReadPolicy": "persistent_footer_indexed_stream", "incomplete": bool(footer.get("incomplete")),
                             "sourceSha256": sha, "sampleStreamDescriptors": descriptors, "videoStreams": [],
                             "firstSampleSessionTimeNs": str(min(times) if times else 0), "sampleEndSessionTimeNs": str(end),
                             "lastSampleSessionTimeNs": str(max(0, last_sample - origin)),
                             "prefixBlocksRead": prefix_blocks, "sourceBytes": self.source.stat().st_size}
            self.metadata["bodyModelDefinitions"] = models
            if self.clock is not None: self.metadata["bodyClock"] = self.clock.describe()
            # MRX stores Opus as one appended compressed record, not timestamped audio
            # chunks. Locate that record through the footer; PCM is decoded by Unity
            # only in bounded seek windows, never for the whole take.
            if include_audio and footer.get("n_audio"):
                mapped = create_audio_map(self.source, self.directory / "audio.sraudio")
                audio_path = "audio.sraudio"
                if mapped:
                    info, duration = mapped
                    self.metadata["audioReadPolicy"] = "direct_mrx_raw_block_virtual_ogg"
                else:
                    audio = read_audio(self.source, with_blob=True)
                    if not audio or audio[0] is None or audio[1] is None:
                        raise ValueError("The indexed MRX audio record is missing or corrupt")
                    info, blob = audio
                    audio_path = "audio.ogg"
                    (self.directory / audio_path).write_bytes(blob)
                    duration = opus_duration_ns(blob)
                    self.metadata["audioReadPolicy"] = "legacy_compressed_block_extraction"
                if duration is None: raise ValueError("MRX Opus duration is unavailable")
                self.metadata["audio"] = dict({"path": audio_path, "info": info}, **audio_placement(info, origin, duration))
                start, duration = int(self.metadata["audio"]["sessionTimeNs"]), int(self.metadata["audio"]["durationNs"])
                self.metadata["sampleEndSessionTimeNs"] = str(max(end, start + duration))
                self.metadata["firstSampleSessionTimeNs"] = str(min(int(self.metadata["firstSampleSessionTimeNs"]), start) if times else start)
            self.stamp = (self.source.stat().st_size, self.source.stat().st_mtime_ns)
            self.reader = mc.MrxDecodedReader()
            if not self.reader.open(str(self.source)): raise ValueError("MRX indexed input stream open failed")
            self.cache, self.previous = [], {}
            self.last_target, self.loaded_until, self.eof = None, None, False
            self.samples_decoded = 0
        except BaseException:
            self.close()
            raise

    def read(self, time):
        stat = self.source.stat()
        if (stat.st_size, stat.st_mtime_ns) != self.stamp: raise ValueError("MRX changed during indexed playback")
        view = self._point(int(time))
        samples = []
        body = view.get("body")
        if body:
            raw = body["data"]
            meta = body["metaJson"]
            if meta != self.meta_cache:
                self.parsed_meta = json.loads(meta) if meta else {}
                self.meta_cache = meta
            item = {"track": "body", "kind": "native", "key": str(body["frameNo"]), "sourcePort": 0,
                    "sessionTimeNs": body["sampleSessionTimeNs"], "timestampNs": str(self.origin + int(body["sampleSessionTimeNs"])),
                    "dataBase64": base64.b64encode(raw).decode(), "meta": self.parsed_meta, "bodyFormat": self.metadata["bodyFormat"]}
            # Body is replayed from dataBase64; decoded natnet/subjects/devices dicts are not consumed (~8x cost).
            samples.append(item)
        for face in view.get("facial", []):
            raw = face["data"]
            item = {"track": "facial", "kind": "native", "key": str(face["stream"]), "sourcePort": face["sourcePort"],
                    "sessionTimeNs": face["sampleSessionTimeNs"], "timestampNs": str(self.origin + int(face["sampleSessionTimeNs"])),
                    "dataBase64": base64.b64encode(raw).decode()}
            try: item["packetAscii"] = bytes(raw).decode("ascii", errors="strict")
            except UnicodeDecodeError: item["wireEncoding"] = "binary"
            samples.append(item)
        return samples

    def _point(self, time):
        target = self.origin + time
        jump = self.last_target is None or time < self.last_target or target > (self.loaded_until or 0) + 1_000_000_000
        if jump:
            self.cache, self.previous, self.eof = [], {}, False
            # A seek decodes only the surrounding footer blocks, not the prefix.
            lower = max(self.origin, target - 1_000_000_000)
            self.reader.seek_samples(lower)
            self.block_cursor = self._seek_block(lower)
            self.loaded_until = target - 1_000_000_000
        while not self.eof and self.loaded_until < min(target + 1_000_000_000, self.input_end_abs):
            if self.block_cursor >= self.input_block_count: self.eof = True; break
            batch = self.correct(self.reader.next_samples())
            self.block_cursor += 1
            if batch is None: self.eof = True; break
            if not batch: continue
            self.samples_decoded += len(batch)
            self.loaded_until = max(self.loaded_until, max(int(item["timestampNs"]) for item in batch))
            self.cache.extend(batch)
        future = []
        for raw in self.cache:
            timestamp = int(raw["timestampNs"])
            key = "body" if raw["track"] == "body" else "facial:" + str(raw["key"])
            if timestamp <= target:
                prior = self.previous.get(key)
                if prior is None or timestamp >= int(prior["timestampNs"]): self.previous[key] = raw
            else: future.append(raw)
        self.cache = future
        if jump:
            missing = [d for d in self.metadata["sampleStreamDescriptors"] if d["track"] == "facial" and int(d["firstSessionTimeNs"]) <= time and "facial:" + str(d["key"]) not in self.previous]
            if missing: self._seed_facial(target, missing)
        body = self.previous.get("body")
        view = {"body": None, "facial": []}
        if body:
            view["body"] = {"sampleSessionTimeNs": str(int(body["timestampNs"]) - self.origin), "frameNo": body["key"], "data": body["data"], "metaJson": body["metaJson"]}
        for key, raw in self.previous.items():
            if key.startswith("facial:"):
                view["facial"].append({"sampleSessionTimeNs": str(int(raw["timestampNs"]) - self.origin), "stream": raw["key"], "sourcePort": raw["sourcePort"], "data": raw["data"]})
        self.last_target = time
        return view

    def _seek_block(self, target):
        # Match native MrxReader.seek's first >= timestamp rule, including nonmonotonic audio tails.
        return next((i for i, time in enumerate(self.block_times) if time >= target), self.input_block_count)

    def _seed_facial(self, target, descriptors):
        # A paused facial stream needs its predecessor. This auxiliary reader emits
        # facial packets only and never reconstructs unrelated body poses.
        reader = mc.MrxFacialReader()
        if not reader.open(str(self.source)): raise ValueError("MRX facial index open failed")
        missing = {"facial:" + str(item["key"]) for item in descriptors}
        lookback = 2_000_000_000
        try:
            while missing:
                lower = max(self.origin, target - lookback)
                reader.seek_samples(lower)
                block_cursor = self._seek_block(lower)
                while True:
                    if block_cursor >= self.input_block_count: break
                    batch = reader.next()
                    block_cursor += 1
                    if batch is None: break
                    reached = False
                    for timestamp, key, port, data in batch:
                        key = "facial:" + str(key)
                        if timestamp > target + 1_000_000_000: reached = True; continue
                        if timestamp <= target and key in missing:
                            prior = self.previous.get(key)
                            if prior is None or timestamp > int(prior["timestampNs"]):
                                self.previous[key] = {"track": "facial", "key": key.split(":", 1)[1], "sourcePort": port, "data": data, "timestampNs": str(timestamp)}
                    if reached: break
                missing.difference_update(self.previous)
                if lower == self.origin: break
                lookback *= 2
        finally: reader.close()

    def close(self):
        if self.reader is not None: self.reader.close(); self.reader = None
        if self.directory.exists(): shutil.rmtree(self.directory)


def dispatch(request):
    request = json.loads(request)
    action = request["action"]
    if action == "open":
        stream = TimelineStream(request["source"], request["cache"], request.get("audio", True), request.get("expectedSha"))
        handle = request.get("handle") or uuid.uuid4().hex
        _streams[handle] = stream
        result = {"handle": handle, "directory": str(stream.directory), "metadata": stream.metadata}
    elif action == "read": result = {"samples": _streams[request["handle"]].read(request["timeNs"])}
    elif action == "close":
        stream = _streams.pop(request["handle"], None)
        if stream: stream.close()
        result = {}
    else: raise ValueError("Unknown indexed stream operation")
    return json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
