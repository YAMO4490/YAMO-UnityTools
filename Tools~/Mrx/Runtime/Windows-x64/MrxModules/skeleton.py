#!/usr/bin/env python3
"""NatNet FRAMEOFDATA -> 서브젝트별 스켈레톤 추출 (3D 프리뷰/내보내기용).

각 서브젝트: { id, name, seg_names[], parents[], pos[(x,y,z) mm], rot[3x3 row-major 글로벌] }
 - 출력 계약은 CGStream 시절과 동일(소비자 gl_preview/export 무수정):
   parents = 1-based 인덱스(0=루트), pos = mm, Z-up, rot = 글로벌 회전.
 - 입력은 NatNet 4.2 패킷(파싱은 mocap_core.nn_frame — C++ 과 단일 구현).
 - Motive 본 데이터는 Local(부모 상대) + 루트만 글로벌 → 모델 정의(MODELDEF json)의
   본 계층으로 FK 합성해 글로벌을 만든다. 좌표 변환: Y-up m → Z-up mm, v' = (x, -z, y)×1000.
 - 모델 정의는 set_modeldef(json)으로 주입: 라이브 = Session.modeldef_json(),
   재생 = UnifiedPlayer.body_meta_json(), 파일 = MrxIndexedReader.body_frame_at_ns()["meta_json"]
   (프레임별 MODELDEF) 또는 MrxIndexedReader.body_meta_json().
"""
import json
import math
from functools import lru_cache

_MDEF_RAW = None
_MDEF = None          # {"skeletons":[{id,name,bones:[(bone_id, name, parent_id)]}], "rb": {id:name}, "devices":[...]}
_MDEF_UNSET = object()


def set_modeldef(js):
    """모델 정의 JSON 주입(동일 문자열이면 no-op). None/빈문자열 = 해제."""
    global _MDEF_RAW, _MDEF
    if js == _MDEF_RAW:
        return
    _MDEF_RAW = js
    _MDEF = _build_mdef(js) if js else None


def _build_mdef(js):
    if isinstance(js, bytearray):
        js = bytes(js)
    if not isinstance(js, (str, bytes)):
        return None
    return _cached_mdef(js)


@lru_cache(maxsize=16)
def _cached_mdef(js):
    try:
        j = json.loads(js)
    except Exception:
        return None
    out = {"skeletons": {}, "rb": {}, "devices": j.get("devices", [])}
    for sk in j.get("skeletons", []):
        name = sk.get("name", "?")
        prefix = name + "_"
        bones = []
        for b in sk.get("bones", []):
            bn = b.get("name", "")
            if bn.startswith(prefix):       # "001_Hip" -> "Hip"
                bn = bn[len(prefix):]
            bones.append((int(b.get("id", 0)), bn, int(b.get("parent", 0))))
        id2idx = {bid: i for i, (bid, _, _) in enumerate(bones)}
        parents = []                        # 1-based 인덱스 (0=루트) — 기존 계약
        for i, (bid, _, pid) in enumerate(bones):
            parents.append(id2idx[pid] + 1 if pid in id2idx and id2idx[pid] != i else 0)
        order = _fk_order(parents)
        if order is None:
            # 순환 계층은 FK로 글로벌을 정의할 수 없다. 잘못된 포즈 대신 이 스켈레톤을 제외한다.
            continue
        out["skeletons"][int(sk.get("id", 0))] = {
            "name": name, "bones": bones, "id2idx": id2idx, "parents": parents, "order": order}
    for rb in j.get("rigid_bodies", []):
        out["rb"][int(rb.get("id", 0))] = rb.get("name", "rb")
    return out


def _fk_order(parents):
    """부모가 항상 자식보다 먼저 오는 처리 순서(위상 정렬). 순환이면 None.

    MODELDEF의 본 순서가 부모-먼저라는 보장은 없다. 자식이 먼저 나오면 이전 구현은
    그 본을 루트처럼 취급해 로컬 값을 글로벌로 오해했다.
    """
    n = len(parents)
    children = [[] for _ in range(n)]
    roots = []
    for i, p in enumerate(parents):
        pi = int(p) - 1
        if 0 <= pi < n and pi != i:
            children[pi].append(i)
        else:
            roots.append(i)
    order = []
    stack = list(reversed(roots))
    while stack:
        i = stack.pop()
        order.append(i)
        stack.extend(reversed(children[i]))
    return order if len(order) == n else None


def _quat_to_mat(qx, qy, qz, qw):
    n = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if n == 0:
        return (1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0)
    x, y, z, w = qx / n, qy / n, qz / n, qw / n
    return (1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
            2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
            2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y))


def _mat_mul(a, b):
    return (a[0] * b[0] + a[1] * b[3] + a[2] * b[6], a[0] * b[1] + a[1] * b[4] + a[2] * b[7], a[0] * b[2] + a[1] * b[5] + a[2] * b[8],
            a[3] * b[0] + a[4] * b[3] + a[5] * b[6], a[3] * b[1] + a[4] * b[4] + a[5] * b[7], a[3] * b[2] + a[4] * b[5] + a[5] * b[8],
            a[6] * b[0] + a[7] * b[3] + a[8] * b[6], a[6] * b[1] + a[7] * b[4] + a[8] * b[7], a[6] * b[2] + a[7] * b[5] + a[8] * b[8])


def _mat_vec(m, v):
    return (m[0] * v[0] + m[1] * v[1] + m[2] * v[2],
            m[3] * v[0] + m[4] * v[1] + m[5] * v[2],
            m[6] * v[0] + m[7] * v[1] + m[8] * v[2])


# Y-up(m) -> Z-up(mm): v' = (x, -z, y)×1000. 회전은 M' = C·M·Cᵀ (C = Rx(+90°)).
def _pos_zup_mm(p):
    return (p[0] * 1000.0, -p[2] * 1000.0, p[1] * 1000.0)


def _rot_zup(m):
    # C = [[1,0,0],[0,0,-1],[0,1,0]] (row-major) 에 대해 C·M·Cᵀ 를 전개한 닫힌식.
    return (m[0], -m[2], m[1],
            -m[6], m[8], -m[7],
            m[3], -m[5], m[4])


def parse_subjects(frame, mdef_json=_MDEF_UNSET, include_untracked=False):
    """NatNet 패킷 -> [{id, name, seg_names, parents, pos, rot}].

    스켈레톤은 모델 정의(set_modeldef)의 본 계층으로 FK 합성 — 정의가 없으면 스켈레톤은
    건너뛴다(로컬 좌표를 글로벌로 해석할 수 없음). 리지드바디(소품)는 정의 없이도 1세그
    서브젝트로 반환(kind="rigid_body"). include_untracked=True면 추적 무효 RB도
    tracking=[False]로 포함한다(편집 베이크가 서브젝트 집합을 프레임마다 유지하기 위함).
    각 서브젝트의 "local"은 프레임의 원본 로컬 값(f32 그대로)으로, 변형 없는 재기록이
    float 왕복 없이 원본 비트를 보존하게 한다.
    """
    import mocap_core as mc
    fr = mc.nn_frame(bytes(frame))
    if not fr.get("ok"):
        return []
    return parse_subjects_decoded(fr, _MDEF if mdef_json is _MDEF_UNSET else (_build_mdef(mdef_json) if mdef_json else None),
                                  include_untracked=include_untracked)


def parse_subjects_decoded(fr, mdef, include_untracked=False):
    """Use a worker-owned decoded frame and model definition without parsing again."""
    if not fr.get("ok"): return []
    subjects = []
    # 명시 MODELDEF는 이 호출에만 적용한다. export worker/라이브 프리뷰가 서로의
    # 모듈 전역을 바꾸지 않아 frame과 다른 revision의 계층을 섞지 않는다.
    mdef = mdef or {"skeletons": {}, "rb": {}}
    for sid, bones in fr["skeletons"]:
        sk = mdef["skeletons"].get(sid)
        if not sk:
            continue
        by_id = {b[0]: b for b in bones}        # bone_id(lo16) -> (id, x,y,z, qx,qy,qz,qw, params)
        n = len(sk["bones"])
        gpos = [None] * n
        grot = [None] * n
        parents = sk["parents"]
        names = [bname for _bid, bname, _pid in sk["bones"]]
        rows = [by_id.get(bid) for bid, _bname, _pid in sk["bones"]]
        if any(b is None for b in rows):         # 프레임에 없는 본 — 구조 불일치
            continue
        params = [int(b[8]) for b in rows]
        tracking = [bool(p & 1) for p in params]
        local = [tuple(b[1:8]) for b in rows]
        order = sk.get("order") or _fk_order(parents) or list(range(n))
        for i in order:                          # 위상 순서: 부모가 항상 먼저 해석된다
            b = rows[i]
            lp = (b[1], b[2], b[3])
            lr = _quat_to_mat(b[4], b[5], b[6], b[7])
            pi = parents[i] - 1
            if pi < 0 or gpos[pi] is None:       # 루트: 값이 곧 글로벌
                gpos[i] = lp
                grot[i] = lr
            else:
                off = _mat_vec(grot[pi], lp)
                gpos[i] = (gpos[pi][0] + off[0], gpos[pi][1] + off[1], gpos[pi][2] + off[2])
                grot[i] = _mat_mul(grot[pi], lr)
        subjects.append({
            "id": sid,
            "name": sk["name"],
            "seg_names": names,
            # Motive의 출력 이름 규칙(Motive/BVH/FBX)과 무관하게 리타게팅한다.
            # Spine2 등은 규칙마다 다른 본을 뜻하므로 MODELDEF wire ID를 보존한다.
            "bone_ids": [bid for bid, _name, _parent in sk["bones"]],
            "parents": list(parents),
            "pos": [_pos_zup_mm(p) for p in gpos],
            "rot": [_rot_zup(m) for m in grot],
            "tracking": tracking,
            "params": params,
            "local": local,
        })
    for rb in fr["rigid_bodies"]:
        rid = rb[0]
        tracked = bool(int(rb[8]) & 1)
        if not tracked and not include_untracked:   # tracking invalid — 표시 생략
            continue
        subjects.append({
            "id": 0x10000 + rid,                 # 스켈레톤 id 와 충돌 방지
            "kind": "rigid_body",
            "rb_id": int(rid),
            "name": mdef["rb"].get(rid, f"RB{rid}"),
            "seg_names": [mdef["rb"].get(rid, f"RB{rid}")],
            "parents": [0],
            "pos": [_pos_zup_mm((rb[1], rb[2], rb[3]))],
            "rot": [_rot_zup(_quat_to_mat(rb[4], rb[5], rb[6], rb[7]))],
            "tracking": [tracked],
            "params": [int(rb[8])],
            "local": [tuple(rb[1:8])],
        })
    return subjects


def parse_devices(frame, mdef_json=_MDEF_UNSET):
    """NatNet 디바이스(페이셜/장갑) 채널 -> [{id, name, channels[], values[]}].

    values[i] = 이 프레임의 마지막 샘플(없으면 None). 채널 이름은 모델 정의에서.
    """
    import mocap_core as mc
    fr = mc.nn_frame(bytes(frame))
    if not fr.get("ok"):
        return []
    return parse_devices_decoded(fr, _MDEF if mdef_json is _MDEF_UNSET else (_build_mdef(mdef_json) if mdef_json else None))


def parse_devices_decoded(fr, mdef):
    """Share the decoded frame with subjects while retaining per-frame MODELDEF."""
    if not fr.get("ok"): return []
    descs = (mdef or {}).get("devices", [])
    by_id = {}
    for i, d in enumerate(descs):
        by_id.setdefault(int(d.get("id", 0)), []).append(d)
    used = {k: 0 for k in by_id}
    out = []
    for did, chs in fr["devices"]:
        desc = None
        if did in by_id and used[did] < len(by_id[did]):   # 같은 id 다중 디바이스(iFacialMocap×2) 순서 매칭
            desc = by_id[did][used[did]]
            used[did] += 1
        vals = [c[-1] if c else None for c in chs]
        out.append({
            "id": did,
            "name": desc.get("name", f"dev{did}") if desc else f"dev{did}",
            "channels": list(desc.get("channels", [])) if desc else [f"ch{i}" for i in range(len(vals))],
            "values": vals,
        })
    return out


# iFacialMocap NatNet 디바이스 채널 중 블렌드셰이프가 아닌 것(메타).
_FACIAL_NONBS = {"sentinelPort", "trackingStatus", "hapihapi"}


def _norm_arkit(ch):
    """iFacialMocap 채널명 → ARKit 표준명. browDown_L→browDownLeft, eyeBlink_R→eyeBlinkRight."""
    if ch.endswith("_L"):
        return ch[:-2] + "Left"
    if ch.endswith("_R"):
        return ch[:-2] + "Right"
    return ch


def extract_facial(frame, mdef_json=_MDEF_UNSET):
    """바디 NatNet 프레임의 iFacialMocap 디바이스 채널 → {ARKit 표준명: 0~1 float}.

    Motive NatNet 통합 페이셜 — 별도 ARKit UDP 없이 바디 스트림에 실려 옴. 값은 0~100 스케일을
    0~1 로 정규화. 헤드 포즈는 없음(머리 회전은 바디 Head 본이 담당). 디바이스 없으면 {}.
    """
    out = {}
    for d in parse_devices(frame, mdef_json):
        nm = d["name"].lower()
        if "facial" not in nm and "ifm" not in nm:
            continue
        for ch, v in zip(d["channels"], d["values"]):
            if v is None or ch in _FACIAL_NONBS:
                continue
            out[_norm_arkit(ch)] = v / 100.0
    return out


def bones(subject):
    """[(i, parent_index)] 쌍. parents는 1-based pid(0=루트)이므로 pid-1로 변환."""
    out = []
    n = len(subject["pos"])
    for i, p in enumerate(subject["parents"]):
        pi = p - 1  # 1-based pid -> 0-based index
        if 0 <= pi < n and pi != i:
            out.append((i, pi))
    return out


if __name__ == "__main__":
    import glob
    import os
    import mocap_core as mc

    cands = sorted(glob.glob("recordings/*.mrx"), key=os.path.getsize)
    p = cands[0]
    print("file:", p)
    # 전체 디코드 없이 인덱스 리더로 테이크 중간 프레임 1개만 복원한다.
    reader = mc.MrxIndexedReader()
    assert reader.open(p), p
    mid = reader.first_ts() + int(reader.duration_s() * 1e9 / 2)
    got = reader.body_frame_at_ns(mid)
    reader.close()
    assert got["ok"], "body frame 없음"
    set_modeldef(got.get("meta_json") or None)
    print("version:", reader.version(), "body frames:", reader.n_body())
    frame = got["data"]
    subs = parse_subjects(frame)
    print("subjects:", len(subs))
    for s in subs[:6]:
        bs = bones(s)
        print(f"  {s['name']:12s} nseg={len(s['pos'])} bones={len(bs)} "
              f"names={s['seg_names'][:3]} parents={s['parents'][:6]}")
        xs = [q[0] for q in s["pos"]]; zs = [q[2] for q in s["pos"]]
        if xs:
            print(f"      X[{min(xs):.0f},{max(xs):.0f}] Z[{min(zs):.0f},{max(zs):.0f}] mm")
    for d in parse_devices(frame):
        nv = sum(1 for v in d["values"] if v is not None)
        print(f"  dev {d['name']:28s} ch={len(d['channels'])} fresh={nv}")
