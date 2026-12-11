"""Clutter-push scenes from a seed: the draw (settings_for), the scene (generate) and the retries over sub-seeds."""
from __future__ import annotations

import copy
import hashlib
import json
import math

import numpy as np

from vector_env import __version__

from . import assets
from .compose import SceneError, compose, footprint, gap
from .node import sim
from .settings import env_config, part_lists

KEYS = ("scene_id", "seed", "xml", "meta", "checkpoint", "state_hash", "target", "goal", "env")
SEED_TRIES = 8


def default_draw() -> dict:
    return copy.deepcopy(env_config()["draw"])


def task_version() -> int:
    return int(env_config()["task"]["version"])


def merged_draw(draw: dict | None = None) -> dict:
    """env.yaml `draw` with `draw` over it; `place` and `goal` are merged key by key. `count` (one number) sets the
    number of parts, else the seed picks one of `counts`."""
    D = default_draw()
    for k, v in (draw or {}).items():
        D[k] = {**D[k], **v} if k in ("place", "goal") and isinstance(v, dict) else copy.deepcopy(v)
    return D


def count_for(seed: int, draw: dict | None = None) -> int:
    """The parts of a scene: the draw's `count`, else `counts`[seed mod len(counts)] (4, 8 or 12, in turn over the
    seeds)."""
    D = merged_draw(draw)
    if D.get("count") is not None:
        n = D["count"]
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise SceneError("count must be a whole number of at least 1")
        return n
    c = D["counts"]
    return int(c[int(seed) % len(c)])


def settings_for(seed: int, draw: dict | None = None, bundle=None) -> dict:
    """The scene settings of a seed: `count_for` parts, each lying on one of its faces; the first (the target) drawn
    among the parts that passed the push test, the others among the parts that passed the rest test (first a shape
    class, then a part of it), no part twice; the place and goal constraints, and the draw's `control` and `rules` as
    they are."""
    D = merged_draw(draw)
    n = count_for(seed, D)
    L = part_lists()
    tids = sorted(L["targets"])
    if not tids:
        raise SceneError("no part may be the target")
    rng = np.random.default_rng([int(seed), 0xC1A7])
    t = tids[int(rng.integers(len(tids)))]
    tf = sorted(L["targets"][t])
    parts = [{"id": t, "face": tf[int(rng.integers(len(tf)))]}]
    classes = {c: sorted(i for i in ids if i != t) for c, ids in sorted(L["clutter"].items())}
    for _ in range(n - 1):
        live = [c for c in classes if classes[c]]
        if not live:
            break
        c = live[int(rng.integers(len(live)))]
        i = classes[c].pop(int(rng.integers(len(classes[c]))))
        faces = L["clutter"][c][i]
        parts.append({"id": i, "face": faces[int(rng.integers(len(faces)))]})
    out = {"parts": parts, "push": {"place": copy.deepcopy(D["place"]), "goal": copy.deepcopy(D["goal"])}}
    for k in ("control", "rules"):
        if D.get(k):
            out[k] = copy.deepcopy(D[k])
    return out


def env_info(bundle=None) -> dict:
    a = assets.info(bundle)
    return {"version": __version__, "task": task_version(), "assets_version": a["version"], "assets_sha256": a["sha256"]}


def _mat(q) -> np.ndarray:
    w, x, y, z = (float(v) for v in q)
    n = w * w + x * x + y * y + z * z
    s = 2.0 / n
    return np.array([[1 - s * (y * y + z * z), s * (x * y - z * w), s * (x * z + y * w)],
                     [s * (x * y + z * w), 1 - s * (x * x + z * z), s * (y * z - x * w)],
                     [s * (x * z - y * w), s * (y * z + x * w), 1 - s * (x * x + y * y)]])


def _settled(sc: dict, s: dict) -> dict:
    """Checks of the settled scene: every part on the table and at rest, the target lying flat as it rests (its up axis
    within `flat_tol` of vertical), still at least `min_dist` from its goal (less 1 cm) and the goal's footprint still
    `clear` (less 2 mm) of every other part's. Returns where the target rests."""
    if s.get("outside"):
        raise SceneError(f"parts {s['outside']} left the table while settling")
    if not s.get("rested"):
        raise SceneError("the parts do not come to rest")
    M = sc["meta"]
    P, G = M["push"], sc["settings"]["push"]["goal"]
    T, poses, lay = P["target"], s["poses"], {r["i"]: r for r in sc["layout"]}
    R = _mat(poses[T][3:])
    if float((R @ np.asarray(P["up"]))[2]) < math.cos(M["config"]["rules"]["flat_tol"]):
        raise SceneError("the target does not lie flat as it rests")
    ref = np.asarray(poses[T][:3]) + R @ np.asarray(P["ref"])
    ax = R @ np.asarray(P["axis"])
    yaw = math.atan2(float(ax[1]), float(ax[0]))
    g = P["goal"]
    dist = math.hypot(g["x"] - ref[0], g["y"] - ref[1])
    if dist < G["min_dist"] - 0.01:
        raise SceneError("the target came to rest too near its goal")
    sym = int(P["sym"])
    dyaw = abs((((g["yaw"] - yaw) * sym + math.pi) % (2 * math.pi) - math.pi) / sym)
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
    sc = compose(copy.deepcopy(settings) if settings else settings_for(seed, draw, bundle), seed, bundle)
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
    """The scene of the first of seed0, seed0 + 1, ... (tries of them) whose draw meets the constraints; every one of
    them has seed0's number of parts (`count_for(seed0)`)."""
    gen = generate_fn or generate
    extra = {} if bundle is None else {"bundle": assets.resolve(bundle)}
    draw = {**(draw or {}), "count": count_for(int(seed0), draw)}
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
