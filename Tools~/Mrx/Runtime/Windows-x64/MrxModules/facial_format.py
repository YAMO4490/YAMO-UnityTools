"""ARKit/iFacialMocap 텍스트 페이셜 패킷 파싱 / 양자화 / 복원 — mocap_core(cpp/facial.hpp) 래퍼.

지원 와이어 포맷:
    name-value|...|=head#f1,f2,...,f6
    name&value|...|=head#f1,...,f6|rightEye#f1,f2,f3|leftEye#f1,f2,f3

파싱/스키마 추론/양자화/복원은 네이티브 단일 구현(facial.hpp)에 위임한다. 이 모듈은 기존
Python API(parse_packet/split_fields/FacialSchema/quantize/dequantize)와 예외 계약(ValueError)만
유지한다. 순수 Python 레퍼런스는 tests/reference_facial.py(교차검증 테스트 전용)에 있다.
"""
import json

import mocap_core as _mc

HEAD_PREFIX = "=head#"
EXTRA_POSE_PREFIXES = ("rightEye#", "leftEye#", "=rightEye#", "=leftEye#")


def _native(call, *args):
    """네이티브 오류(RuntimeError 등)를 기존 계약인 ValueError로 통일한다."""
    try:
        return call(*args)
    except ValueError:
        raise
    except (RuntimeError, IndexError) as exc:
        raise ValueError(str(exc)) from exc


def parse_packet(payload):
    """패킷을 엄격히 구조화한다. 미지원/손상 필드는 호출자가 raw로 폴백하도록 거부한다.

    반환: {"bs": [(name, value_str)], "head": [str], "extras": [(prefix, [str])], "bs_sep": "-"|"&"}
    """
    parsed = _native(_mc.facial_parse_fields, bytes(payload))
    return {"bs": [tuple(item) for item in parsed["bs"]],
            "head": list(parsed["head"]),
            "extras": [(prefix, list(values)) for prefix, values in parsed["extras"]],
            "bs_sep": parsed["bs_sep"]}


def split_fields(payload):
    """패킷 → ([(name, value_str), ...], [head_value_str, ...])."""
    parsed = parse_packet(payload)
    return parsed["bs"], parsed["head"]


class FacialSchema:
    """첫 패킷에서 블렌드셰이프 이름/개수와 헤드 float 개수를 추출한 고정 스키마.

    저장 파일 헤더(JSON)에 직렬화되어, 복원 시 동일 스키마로 ASCII를 재구성한다.
    """

    def __init__(self, names, head_count, bs_decimals=3, head_decimals=6,
                 bs_bytes=2, bs_signed=False, bs_sep="-", extra_groups=None):
        self.names = list(names)
        self.n_bs = len(self.names)
        self.head_count = head_count
        self.bs_decimals = bs_decimals
        self.head_decimals = head_decimals
        self.bs_bytes = bs_bytes
        self.bs_signed = bool(bs_signed)
        self.bs_sep = bs_sep or "-"
        self.extra_groups = list(extra_groups or [])
        self.bs_scale = 10 ** bs_decimals
        self.head_scale = 10 ** head_decimals
        # facial.hpp와 같이 음수 count는 값 0개로 취급한다.
        self.quant_size = self.n_bs * self.bs_bytes + self.head_count * 4
        self.quant_size += sum(max(0, int(g.get("count", 0))) * 4 for g in self.extra_groups)
        self._json = None

    @classmethod
    def from_packet(cls, payload):
        d = json.loads(_native(_mc.facial_schema_json, bytes(payload)))
        # nlohmann json은 키를 정렬한다. 파일에 기록되는 스키마 JSON(json.dumps(to_dict()))이
        # 기존 Python 구현과 바이트 동일하도록 extra 그룹 키 순서를 prefix, count로 되돌린다.
        d["extra_groups"] = [{"prefix": g["prefix"], "count": g["count"]} for g in d.get("extra_groups", [])]
        return cls.from_dict(d)

    def to_dict(self):
        return {
            "names": self.names,
            "head_count": self.head_count,
            "bs_decimals": self.bs_decimals,
            "head_decimals": self.head_decimals,
            "bs_bytes": self.bs_bytes,
            "bs_signed": self.bs_signed,
            "bs_sep": self.bs_sep,
            "extra_groups": self.extra_groups,
        }

    def native_json(self):
        """네이티브 양자화/복원에 넘기는 스키마 JSON(객체별 1회 직렬화)."""
        if self._json is None:
            self._json = json.dumps(self.to_dict())
        return self._json

    @classmethod
    def from_dict(cls, d):
        return cls(d["names"], d["head_count"],
                   d.get("bs_decimals", 3), d.get("head_decimals", 6),
                   d.get("bs_bytes", 2), d.get("bs_signed", False),
                   d.get("bs_sep", "-"), d.get("extra_groups", []))


def quantize(payload, schema):
    """텍스트 페이셜 패킷 -> 양자화 바이트. 같은 블렌드셰이프 집합은 순서가 달라도 된다."""
    return _native(_mc.facial_quantize_schema, bytes(payload), schema.native_json())


def dequantize(q, schema):
    """양자화 바이트 → 텍스트 패킷(bytes) 재구성."""
    return _native(_mc.facial_dequantize_schema, bytes(q), schema.native_json())
