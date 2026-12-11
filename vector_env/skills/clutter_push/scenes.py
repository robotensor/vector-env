"""Clutter-push scenes from a seed: the draw (settings_for), the scene (generate) and the retries over sub-seeds."""
from __future__ import annotations

import copy
import hashlib
import json
import math

import numpy as np

from vector_env import __version__

from . import assets, library
from .compose import SceneError, compose, footprint, gap
from .node import sim
from .settings import env_config

KEYS = ("scene_id", "seed", "xml", "meta", "checkpoint", "state_hash", "target", "goal", "env")
SEED_TRIES = 8


def default_draw() -> dict:
    return copy.deepcopy(env_config()["draw"])


def merged_draw(draw: dict | None = None) -> dict:
    """env.yaml `draw` with `draw` over it; `target` and `goal` are merged key by key."""
    D = default_draw()
    for k, v in (draw or {}).items():
        D[k] = {**D[k], **v} if k in ("target", "goal") and isinstance(v, dict) else copy.deepcopy(v)
    return D


def settings_for(seed: int, draw: dict | None = None, bundle=None) -> dict:
    """The scene settings of a seed: the crate, 6-15 parts of 2-6 kinds (the first kind drawn among the parts that fit
    `target`, the others among the parts that fit the draw), the target and goal constraints, and the draw's `control`
    and `rules`, as they are."""
    D = merged_draw(draw)
    b = assets.resolve(bundle)
    T = D["target"]
    tids = library.ids(b, T["size_mm"], T["mid_mm"], T["thick_mm"], D["mass"])
    gids = library.ids(b, D["size_mm"], D["mid_mm"], D["thin_mm"], D["mass"])
    if not tids or not gids:
        raise SceneError("no library part matches the draw")
    rng = np.random.default_rng([int(seed), 0xC1A7])
    total = int(rng.integers(D["count"][0], D["count"][1] + 1))
    kinds = int(rng.integers(D["kinds"][0], min(D["kinds"][1], total) + 1))
    tk = tids[int(rng.integers(len(tids)))]
    chosen = [tk] + [gids[int(i)] for i in rng.choice(len(gids), min(kinds - 1, len(gids)), replace=False)]
    counts = np.ones(len(chosen), int) + rng.multinomial(total - len(chosen), np.full(len(chosen), 1.0 / len(chosen)))
    parts: dict[str, int] = {}
    for aid, n in zip(chosen, counts):
        parts[aid] = parts.get(aid, 0) + int(n)
    out = {"crate": D["crate"], "crate_pose": dict(D["crate_pose"]), "parts": dict(sorted(parts.items())),
           "target_kind": tk, "push": {"target": copy.deepcopy(T), "goal": copy.deepcopy(D["goal"])}}
    for k in ("control", "rules"):
        if D.get(k):
            out[k] = copy.deepcopy(D[k])
    out["min_parts"] = int(D["count"][0])
    return out


def _compose(settings: dict, seed: int, bundle) -> dict:
    """compose(), with one copy fewer of the most numerous kind (the target's last) while the parts do not fit side by
    side, down to `min_parts`."""
    st = copy.deepcopy(settings)
    floor = int(st.pop("min_parts", 1))
    while True:
        try:
            return compose(st, seed, bundle)
        except SceneError as e:
            if "do not fit side by side" not in str(e) and "of the crate floor" not in str(e):
                raise
            if sum(st["parts"].values()) <= floor:
                raise SceneError(f"{e} (at {floor} parts)") from None
            big = max(st["parts"], key=lambda a: (st["parts"][a] - (0.5 if a == st.get("target_kind") else 0), a))
            st["parts"][big] -= 1
            if st["parts"][big] == 0:
                del st["parts"][big]
                if st.get("target_kind") == big:
                    del st["target_kind"]


def env_info(bundle=None) -> dict:
    a = assets.info(bundle)
    return {"version": __version__, "assets_version": a["version"], "assets_sha256": a["sha256"]}


def _mat(q) -> np.ndarray:
    w, x, y, z = (float(v) for v in q)
    n = w * w + x * x + y * y + z * z
    s = 2.0 / n
    return np.array([[1 - s * (y * y + z * z), s * (x * y - z * w), s * (x * z + y * w)],
                     [s * (x * y + z * w), 1 - s * (x * x + z * z), s * (y * z - x * w)],
                     [s * (x * z - y * w), s * (y * z + x * w), 1 - s * (x * x + y * y)]])


def _settled(sc: dict, s: dict) -> dict:
    """Checks of the settled scene: every part in the crate and at rest, the target lying flat (its up axis within
    `max_tilt` of vertical), its goal footprint still clear of the others and still far and turned enough from where it
    came to rest. Returns where the target rests."""
    if s.get("outside"):
        raise SceneError(f"parts {s['outside']} left the crate while settling")
    if not s.get("rested"):
        raise SceneError("the parts do not come to rest")
    P, st = sc["meta"]["push"], sc["settings"]["push"]
    T, poses, lay = P["target"], s["poses"], {r["i"]: r for r in sc["layout"]}
    R = _mat(poses[T][3:])
    if float((R @ np.asarray(P["up"]))[2]) < math.cos(st["target"]["max_tilt"]):
        raise SceneError("the target does not lie flat")
    ref = np.asarray(poses[T][:3]) + R @ np.asarray(P["ref"])
    ax = R @ np.asarray(P["axis"])
    yaw = math.atan2(float(ax[1]), float(ax[0]))
    g = P["goal"]
    G = st["goal"]
    dist = math.hypot(g["x"] - ref[0], g["y"] - ref[1])
    if dist < G["min_dist"]:
        raise SceneError("the target came to rest too near its goal")
    sym = int(P["sym"])
    dyaw = abs((((g["yaw"] - yaw) * sym + math.pi) % (2 * math.pi) - math.pi) / sym)
    if dyaw < min(G["min_yaw"], 0.8 * math.pi / sym) - 1e-6:
        raise SceneError("the target came to rest too near its goal yaw")
    fg = footprint(lay[T]["verts"], _mat(g["quat"]), g["pos"])
    for i, pose in enumerate(poses):
        if i == T:
            continue
        R = _mat(pose[3:])
        c = np.asarray(pose[:3]) + R @ np.asarray(lay[i]["ref"])
        if math.hypot(g["x"] - c[0], g["y"] - c[1]) >= P["radius"] + lay[i]["r"] + G["clear"]:
            continue
        if gap(fg, footprint(lay[i]["verts"], R, pose[:3])) < G["clear"] - 0.002:
            raise SceneError("a part came to rest on the goal")
    return {"start": {"x": float(ref[0]), "y": float(ref[1]), "yaw": yaw}, "dist_m": round(dist, 6),
            "dyaw_rad": round(dyaw, 6), "sym": sym, "parts": len(poses)}


def generate(seed: int, draw: dict | None = None, *, settings: dict | None = None, bundle=None) -> dict:
    """The scene of one exact seed; SceneError when its draw cannot meet the constraints."""
    bundle = assets.resolve(bundle)
    seed = int(seed)
    sc = _compose(copy.deepcopy(settings) if settings else settings_for(seed, draw, bundle), seed, bundle)
    s = sim(bundle).call({"op": "settle", "scene": {"scene_id": None, "xml": sc["xml"], "meta": sc["meta"]}})
    push = _settled(sc, s)
    g = sc["meta"]["push"]["goal"]
    return {"scene_id": f"p{seed}-{s['state_hash'][:8]}", "seed": seed, "xml": sc["xml"], "meta": sc["meta"],
            "checkpoint": s["checkpoint"], "state_hash": s["state_hash"], "target": int(sc["meta"]["push"]["target"]),
            "goal": {k: g[k] for k in ("x", "y", "yaw")}, "push": push, "env": env_info(bundle)}


def scene_digest(scene: dict) -> str:
    """sha256 over the scene's KEYS as canonical JSON: equal for equal scenes."""
    doc = {k: scene.get(k) for k in KEYS}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verify(scene: dict, bundle=None) -> bool:
    """The scene's checkpoint restores to its state hash in this simulator."""
    if not all(k in scene for k in ("xml", "meta", "checkpoint", "state_hash", "target")):
        return False
    try:
        r = sim(assets.resolve(bundle)).call({"op": "verify", "scene": wire(scene)})
    except Exception:
        return False
    return bool(r.get("ok")) and r.get("state_hash") == scene["state_hash"]


def seed_for(seed: int, index: int, salt: str = "") -> int:
    return int.from_bytes(hashlib.sha256(f"{salt}:{int(seed)}:{int(index)}".encode()).digest()[:6], "big")


def draw_scene(seed0: int, draw: dict | None = None, *, tries: int = SEED_TRIES, generate_fn=None,
               on_error=None, bundle=None) -> tuple[dict | None, Exception | None]:
    """The scene of the first of seed0, seed0 + 1, ... (tries of them) whose draw meets the constraints."""
    gen = generate_fn or generate
    extra = {} if bundle is None else {"bundle": assets.resolve(bundle)}
    err = None
    for k in range(int(tries)):
        try:
            return gen(int(seed0) + k, draw, **extra), None
        except assets.AssetsError:
            raise
        except Exception as e:
            err = e
            if on_error:
                on_error(k, e)
    return None, err


def draw_index(seed: int, index: int, draw: dict | None = None, *, salt: str = "", tries: int = SEED_TRIES,
               generate_fn=None, on_error=None, bundle=None) -> tuple[dict | None, Exception | None]:
    return draw_scene(seed_for(seed, index, salt), draw, tries=tries, generate_fn=generate_fn, on_error=on_error,
                      bundle=bundle)


def wire(scene: dict) -> dict:
    return {k: scene.get(k) for k in ("scene_id", "xml", "meta", "checkpoint", "state_hash", "target")}
