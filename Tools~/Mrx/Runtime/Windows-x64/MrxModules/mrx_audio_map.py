"""Map an appended RAW-Zstd Ogg record without extracting its audio bytes."""
import bisect
import json
from pathlib import Path
import struct
from mrx import read_footer, read_header


def create_audio_map(source, destination):
    source = Path(source).resolve()
    header, footer = read_header(source), read_footer(source)
    if not footer or not footer[2].get('n_audio'): return None
    with source.open('rb') as f:
        f.seek(footer[1][-1][1])
        records, size = struct.unpack('<II', f.read(8))
        compressed_end = f.tell() + size
        if header.get('codec') != 'zstd' or f.read(4) != b'\x28\xb5\x2f\xfd': return None
        descriptor = f.read(1)[0]
        if descriptor & 8: raise ValueError('Reserved Zstd descriptor bit')
        single = (descriptor >> 5) & 1
        if not single: f.read(1)
        f.read((0, 1, 2, 4)[descriptor & 3])
        flag = descriptor >> 6
        f.read((0, 2, 4, 8)[flag] if flag else (1 if single else 0))
        blocks, total = [], 0
        while True:
            block = int.from_bytes(f.read(3), 'little')
            kind, length = (block >> 1) & 3, block >> 3
            if kind != 0: return None  # Compressed blocks require a separate compatibility path.
            offset = f.tell()
            if offset + length > compressed_end: raise ValueError('Truncated MRX audio block')
            blocks.append((total, offset, length))
            total += length
            f.seek(length, 1)
            if block & 1: break
        ends = [start + length for start, _, length in blocks]
        def read_at(position, count):
            result = bytearray()
            while count:
                i = bisect.bisect_right(ends, position)
                start, offset, length = blocks[i]
                take = min(count, start + length - position)
                f.seek(offset + position - start)
                result += f.read(take)
                position += take
                count -= take
            return bytes(result)
        cursor = 5 if int(header.get('version', 1)) >= 3 else 0
        info, audio_start, audio_size = None, None, None
        for _ in range(records):
            ts, track, typ, delta, stream, length = struct.unpack('<QBBBHI', read_at(cursor, 17))
            cursor += 17
            if track == 2 and typ == 0: info = json.loads(read_at(cursor, length))
            if track == 2 and typ == 2: audio_start, audio_size = cursor, length
            cursor += length
        if info is None or audio_start is None: raise ValueError('MRX audio record is missing')
        first = read_at(audio_start, min(audio_size, 512))
        if first[:4] != b'OggS': raise ValueError('MRX audio is not Ogg')
        head = first.find(b'OpusHead')
        if head < 0: raise ValueError('Opus identification header is missing')
        preskip = struct.unpack_from('<H', first, head + 10)[0]
        tail = read_at(audio_start + max(0, audio_size - 65536), min(audio_size, 65536))
        page = -1
        cursor = 0
        while True:
            candidate = tail.find(b'OggS', cursor)
            if candidate < 0: break
            cursor = candidate + 4
            if candidate + 27 > len(tail) or tail[candidate + 4] != 0: continue
            segments = tail[candidate + 26]
            header_end = candidate + 27 + segments
            if header_end > len(tail): continue
            page_end = header_end + sum(tail[candidate + 27:header_end])
            if page_end == len(tail) and tail[candidate + 5] & 4: page = candidate
        if page < 0: raise ValueError('Opus complete final page is unavailable')
        if tail[page + 14:page + 18] != first[14:18]: raise ValueError('Chained Opus requires a separate audio map')
        granule = struct.unpack_from('<Q', tail, page + 6)[0]
        duration = max(0, granule - preskip) * 1000000000 // 48000
        mapped = []
        for start, offset, length in blocks:
            lo, hi = max(start, audio_start), min(start + length, audio_start + audio_size)
            if lo < hi: mapped.append((lo - audio_start, offset + lo - start, hi - lo))
        path_bytes = str(source).encode('utf-8')
        with open(destination, 'wb') as out:
            out.write(b'SRMRXAU1')
            out.write(struct.pack('<I', len(path_bytes)))
            out.write(path_bytes)
            out.write(struct.pack('<QI', audio_size, len(mapped)))
            for block in mapped: out.write(struct.pack('<QQI', *block))
        return info, duration
