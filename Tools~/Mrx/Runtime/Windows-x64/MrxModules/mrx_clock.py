"""Numpy 없는 바디 클럭 모델(mmrp.clock.v1) 평가기 — 아카이브 내보내기와 Unity 동봉 리더가 공유한다.

규칙은 cpp/clock_model.hpp ``ClockModel::map``, take_clock.ClockModel.map과 같다(같은 double 연산).
take_clock은 numpy가 필요해 Unity 임베디드 Python에서 쓸 수 없으므로 스칼라 판을 따로 둔다.

- 대상: 바디 레코드만(x = NatNet frame#). 페이셜은 도착 시각 그대로(MMRP 기본 facial_times와 같음).
- 가드: 오프라인 편집/내보내기 값(late 2s, early 20ms). 모델 밖/가드 밖 레코드는 도착 시각 유지.
- 모델 없는 구버전 테이크는 도착 시각 그대로(MMRP 편집/재생 fallback="arrival").
"""
import bisect
import json
import math

SCHEMA = "mmrp.clock.v1"
LATE_GUARD_NS = 2_000_000_000
EARLY_GUARD_NS = 20_000_000


class BodyClock:
    def __init__(self, doc):
        self.doc = dict(doc)
        segments = []
        for s in self.doc.get("segments") or []:
            seg = (int(s["arr_first"]), int(s["arr_last"]), int(s["x_first"]), int(s["x_last"]),
                   float(s["host_at_x_first"]), float(s["ns_per_x"]))
            if not (seg[5] > 0) or not math.isfinite(seg[4]) or seg[3] < seg[2] or seg[1] < seg[0]:
                continue
            segments.append(seg)
        segments.sort(key=lambda seg: seg[0])
        self.segments = segments
        self._arr_first = [seg[0] for seg in segments]

    @classmethod
    def from_json(cls, value):
        """JSON 문자열/bytes/dict → BodyClock. 스키마 불일치·세그먼트 없음·형식 오류면 None."""
        if value is None or value in ("", b""):
            return None
        try:
            doc = json.loads(value) if isinstance(value, (str, bytes, bytearray)) else dict(value)
            if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
                return None
            clock = cls(doc)
        except (TypeError, ValueError, KeyError):
            return None
        return clock if clock.segments else None

    def map(self, arrival, x, late_guard_ns=LATE_GUARD_NS, early_guard_ns=EARLY_GUARD_NS):
        """(보정 ns, 사용 여부). 해당 세그먼트가 없거나 가드를 벗어나면 (arrival, False)."""
        arrival, x = int(arrival), int(x)
        if x <= 0:
            return arrival, False
        i = bisect.bisect_right(self._arr_first, arrival) - 1
        if i < 0:
            return arrival, False
        arr_first, arr_last, x_first, x_last, host0, slope = self.segments[i]
        last = i == len(self.segments) - 1
        inside = (arrival <= arr_last and x_first <= x <= x_last) or (last and arrival > arr_last and x > x_last)
        if not inside:
            return arrival, False
        t = int(math.floor(host0 + float(x - x_first) * slope + 0.5))
        if arrival - t > late_guard_ns or t - arrival > early_guard_ns:
            return arrival, False
        return t, True

    def describe(self):
        """archive.json용 요약(적용 사실과 가드)."""
        return {"schema": SCHEMA, "source": self.doc.get("source", ""), "segments": len(self.segments),
                "final": bool(self.doc.get("final")), "lateGuardNs": str(LATE_GUARD_NS),
                "earlyGuardNs": str(EARLY_GUARD_NS), "target": "body"}


MODEL_AUDIO_MIN_WINDOWS = 10
MODEL_AUDIO_DRIFT_THRESHOLD_PPM = 2.0
LEGACY_AUDIO_DRIFT_THRESHOLD_PPM = 50.0
OPUS_DECODE_RATE = 48000.0


def _host_at(clock, x):
    """take_clock.ClockModel.host_at과 같은 규칙(도착순 정렬 세그먼트 중 x_first <= x인 마지막)."""
    pick = clock.segments[0]
    for seg in clock.segments:
        if seg[2] <= x:
            pick = seg
    return int(math.floor(pick[4] + float(x - pick[2]) * pick[5] + 0.5))


def audio_clock(info):
    """오디오 헤더 → {"startTs", "ratio", "driftPpm", "source"} (MMRP WAV 내보내기와 같은 규칙).

    ratio = 실효 샘플레이트 / 공칭. 출력(세션) 샘플 k는 원본 위치 k*ratio에서 읽는다.
    - 녹화 오디오 클럭 모델(창 10개 이상): 시작 = 모델의 sample 0 시각(start_ts가 있을 때), |ppm| >= 2면 적용.
    - 없으면 start_ts + end_ts/clock_frames 추정(10s 이상, |ppm| <= 5000, 공칭 = Opus 디코드 48kHz), |ppm| >= 50이면 적용.
    """
    info = dict(info or {})
    start = int(info.get("start_ts") or 0)
    model = BodyClock.from_json(info.get("clock_model"))
    nominal = float(info.get("sr") or 0.0)
    if model is not None and nominal > 0:
        windows = sum(int(s.get("windows") or 0) for s in model.doc.get("segments") or [])
        x_end = max(seg[3] for seg in model.segments)
        if windows >= MODEL_AUDIO_MIN_WINDOWS and x_end > 0:
            first, last = _host_at(model, 0), _host_at(model, x_end)
            if last > first:
                effective = x_end / ((last - first) / 1e9)
                ppm = (effective / nominal - 1.0) * 1e6
                if math.isfinite(ppm) and abs(ppm) <= 5000.0:
                    ratio = effective / nominal if abs(ppm) >= MODEL_AUDIO_DRIFT_THRESHOLD_PPM else 1.0
                    return {"startTs": first if start else start, "ratio": ratio, "driftPpm": ppm, "source": "model"}
    try:
        end, frames = int(info.get("end_ts") or 0), int(info.get("clock_frames") or 0)
    except (TypeError, ValueError):
        end, frames = 0, 0
    if start and end > start and frames > 0 and (end - start) / 1e9 >= 10.0:
        effective = frames / ((end - start) / 1e9)
        ppm = (effective / OPUS_DECODE_RATE - 1.0) * 1e6
        if math.isfinite(ppm) and abs(ppm) <= 5000.0 and ppm:
            ratio = effective / OPUS_DECODE_RATE if abs(ppm) >= LEGACY_AUDIO_DRIFT_THRESHOLD_PPM else 1.0
            return {"startTs": start, "ratio": ratio, "driftPpm": ppm, "source": "legacy"}
    return {"startTs": start, "ratio": 1.0, "driftPpm": 0.0, "source": "nominal"}


def audio_placement(info, origin, source_duration_ns=None):
    """archive.json ``audio``의 세션 시각 필드. duration은 원본 길이 / ratio(세션 시간)."""
    clock = audio_clock(info)
    start = max(0, clock["startTs"] - int(origin))
    result = {"sessionTimeNs": str(start), "clock": {"ratio": clock["ratio"], "driftPpm": clock["driftPpm"],
                                                     "source": clock["source"]}}
    if source_duration_ns is not None:
        duration = int(round(int(source_duration_ns) / clock["ratio"]))
        result.update(durationNs=str(duration), endSessionTimeNs=str(start + duration),
                      sourceDurationNs=str(int(source_duration_ns)))
    return result


def load_body_clock(path):
    """테이크의 바디 클럭 모델(footer 우선, footer 없는 파일은 track 5 스캔). 없으면 None."""
    import mocap_core as mc
    if not hasattr(mc, "mrx_clock_model_json"):
        return None
    return BodyClock.from_json(mc.mrx_clock_model_json(str(path), True))


class BodySampleCorrector:
    """MrxDecodedReader.next_samples() 배치의 바디 ``timestampNs``를 보정 시각으로 바꾼다(제자리).

    원래 도착 시각은 바뀐 레코드에만 ``arrivalTimestampNs``로 남긴다. 통계는 describe()에 들어간다.
    """

    def __init__(self, clock):
        self.clock = clock
        self.body = 0
        self.unmapped = 0

    def __call__(self, batch):
        if self.clock is None or not batch:
            return batch
        for raw in batch:
            if raw["track"] != "body":
                continue
            self.body += 1
            arrival = int(raw["timestampNs"])
            t, used = self.clock.map(arrival, int(raw["key"]))
            if not used:
                self.unmapped += 1
            elif t != arrival:
                raw["arrivalTimestampNs"] = raw["timestampNs"]
                raw["timestampNs"] = str(max(0, t))
        return batch

    def describe(self):
        if self.clock is None:
            return None
        return dict(self.clock.describe(), bodySamples=self.body, unmappedBodySamples=self.unmapped)
