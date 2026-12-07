"""Preserve legacy scene/media analysis, bypass the monolithic RAW audio block."""
import json
from pathlib import Path
import shutil
import tempfile
import mocap_core as mc
import recording_archive as legacy
from mrx_audio_map import create_audio_map
from mrx_clock import audio_placement
from mrx import read_footer


def export_archive_bundle(source, destination, analysis_only=False, **kwargs):
    if not analysis_only: return legacy.export_archive_bundle(source, destination, **kwargs)
    with tempfile.TemporaryDirectory(prefix="mrx-audio-map-") as cache:
        mapping = Path(cache) / "audio.sraudio"
        mapped = create_audio_map(source, mapping)
        if not mapped: return legacy.export_archive_bundle(source, destination, analysis_only=True, **kwargs)
        footer = read_footer(source)
        block_count = len(footer[1]) - 1
        original = legacy.iter_raw_records
        def without_appended_audio(path, allow_truncated_tail=False):
            reader = mc.MrxRawReader(str(path), allow_truncated_tail)
            while reader.block_index() < block_count:
                batch = reader.next()
                if not batch: break
                yield from batch
        # Native bridge serializes imports. Restore this override even on cancellation.
        legacy.iter_raw_records = without_appended_audio
        try: result = legacy.export_archive_bundle(source, destination, analysis_only=True, **kwargs)
        finally: legacy.iter_raw_records = original
        bundle = Path(destination)
        metadata_path = bundle / "archive.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        info, duration = mapped
        shutil.copyfile(mapping, bundle / "audio.sraudio")
        metadata["audio"] = dict({"path": "audio.sraudio", "info": info}, **audio_placement(info, metadata["originMmrpTimeNs"], duration))
        start, duration = int(metadata["audio"]["sessionTimeNs"]), int(metadata["audio"]["durationNs"])
        metadata["audioReadPolicy"] = "direct_mrx_raw_block_virtual_ogg"
        metadata["sampleEndSessionTimeNs"] = str(max(int(metadata.get("sampleEndSessionTimeNs", 0)), start + duration))
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        return result
