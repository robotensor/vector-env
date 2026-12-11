"""Clutter-push scenes from a seed: the draw (settings_for), the scene (generate) and the retries over sub-seeds."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from vector_env import __version__

from . import assets, library
from .compose import TURN_DRAW, SceneError, compose, footprint, gap, near_parts, no_clean_path, sym_turn
from .node import sim
from .settings import env_config, part_lists

KEYS = ("scene_id", "seed", "xml", "meta", "checkpoint", "state_hash", "target", "goal", "env")
SEED_TRIES = 8
MERGED = ("place", "goal", "block", "pile", "clutter")


def default_draw() -> dict:
    return copy.deepcopy(env_config()["draw"])


def task_version() -> int:
    return int(env_config()["task"]["version"])


def merged_draw(draw: dict | None = None) -> dict:
    """env.yaml `draw` with `draw` over it; `place`, `goal`, `block`, `pile` and `clutter` are merged key by key,
    `tiers` is replaced whole. `tier` (an index into `tiers`) picks the tier, else the seed picks it."""
    D = default_draw()
    for k, v in (draw or {}).items():
        D[k] = {**D[k], **v} if k in MERGED and isinstance(v, dict) else copy.deepcopy(v)
    return D


def _tiers(D: dict) -> list[dict]:
    T = D.get("tiers")
    if not isinstance(T, list) or not T or not all(
            isinstance(t, dict) and set(t) == {"parts", "gap"} and isinstance(t["parts"], int)
            and not isinstance(t["parts"], bool) and t["parts"] >= 2 and isinstance(t["gap"], (int, float))
            and not isinstance(t["gap"], bool) and t["gap"] >= 0 for t in T):
        raise SceneError("tiers must be a list of {parts (a whole number of at least 2), gap (m)}")
    return T


def tier_for(seed: int, draw: dict | None = None) -> int:
    """The tier of a scene: the draw's `tier`, else seed mod len(tiers) (the tiers take turns over the seeds)."""
    D = merged_draw(draw)
    T = _tiers(D)
    k = D.get("tier")
    if k is not None:
        if not isinstance(k, int) or isinstance(k, bool) or not 0 <= k < len(T):
            raise SceneError(f"tier must be a whole number 0-{len(T) - 1}")
        return k
    return int(seed) % len(T)


def count_for(seed: int, draw: dict | None = None) -> int:
    """The parts lying on the table in a scene (the target among them): its tier's `parts`."""
    D = merged_draw(draw)
    return int(_tiers(D)[tier_for(seed, D)]["parts"])


def _targets(turn: float) -> dict:
    """The target list's parts and faces whose symmetry lets them turn by `turn` + 0.05 rad (pi / sym at least that)."""
    out = {}
    for t, faces in part_lists()["targets"].items():
        ok = sorted(f for f, sym in faces.items() if math.pi / int(sym) >= turn + TURN_DRAW)
        if ok:
            out[t] = ok
    return out


def _clutter(bundle, min_height: float, min_width: float) -> dict:
    """The clutter list (class -> id -> faces) less the parts lower than `min_height` lying flat or narrower than
    `min_width` (their second side)."""
    keep = set(library.ids(Path(assets.resolve(bundle)), [0, 1e9], min_width * 1000, min_height * 1000, [0, 1e9]))
    return {c: {i: f for i, f in sorted(ids.items()) if i in keep} for c, ids in sorted(part_lists()["clutter"].items())}


def settings_for(seed: int, draw: dict | None = None, bundle=None) -> dict:
    """The scene settings of a seed: its tier's `parts` lying flat on the table, then `pile.parts` resting on them,
    each lying on one of its faces; the first (the target) drawn among the parts and faces of the target list that can
    turn by `goal.turn`, the others among the parts of the clutter list at least `clutter.min_height` high and
    `clutter.min_width` wide (first a shape class, then a part of it), no part twice; the place (with the tier's
    `gap`), goal, block and pile settings, and the draw's `control` and `rules` as they are."""
    D = merged_draw(draw)
    tier = _tiers(D)[tier_for(seed, D)]
    n = int(tier["parts"]) + int(D["pile"]["parts"])
    T = _targets(float(D["goal"]["turn"]))
    tids = sorted(T)
    if not tids:
        raise SceneError("no part may be the target")
    rng = np.random.default_rng([int(seed), 0xC1A7])
    t = tids[int(rng.integers(len(tids)))]
    tf = T[t]
    parts = [{"id": t, "face": tf[int(rng.integers(len(tf)))]}]
    C = _clutter(bundle, float(D["clutter"]["min_height"]), float(D["clutter"]["min_width"]))
    classes = {c: sorted(i for i in ids if i != t) for c, ids in C.items()}
    for _ in range(n - 1):
        live = [c for c in classes if classes[c]]
        if not live:
            raise SceneError(f"the clutter list holds fewer than {n - 1} parts")
        c = live[int(rng.integers(len(live)))]
        i = classes[c].pop(int(rng.integers(len(classes[c]))))
        faces = C[c][i]
        parts.append({"id": i, "face": faces[int(rng.integers(len(faces)))]})
    push = {"place": {**copy.deepcopy(D["place"]), "gap": float(tier["gap"])}, "goal": copy.deepcopy(D["goal"]),
            "block": copy.deepcopy(D["block"]), "pile": copy.deepcopy(D["pile"])}
    out = {"parts": parts, "push": push}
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
    within `flat_tol` of vertical), still at least `min_dist` from its goal (less 1 cm), its turn to the goal (modulo
    its symmetry) at least `turn`, the goal's footprint still `clear` (less 2 mm) of every other part's and within
    `near` of at least one, and the no-clean-path check on the settled footprints. Returns where the target rests."""
    if s.get("outside"):
        raise SceneError(f"parts {s['outside']} left the table while settling")
    if not s.get("rested"):
        raise SceneError("the parts do not come to rest")
    M = sc["meta"]
    P, G, B = M["push"], sc["settings"]["push"]["goal"], sc["settings"]["push"]["block"]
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
    dyaw = sym_turn(yaw, g["yaw"], sym)
    if dyaw < G["turn"]:
        raise SceneError("the target came to rest turned too near its goal's yaw")
    fs = footprint(lay[T]["verts"], R, poses[T][:3])
    fg = footprint(lay[T]["verts"], _mat(g["quat"]), g["pos"])
    others = [footprint(lay[i]["verts"], _mat(pose[3:]), pose[:3]) for i, pose in enumerate(poses) if i != T]
    if any(gap(fg, f) < G["clear"] - 0.002 for f in others):
        raise SceneError("a part came to rest on the goal")
    near = near_parts(fg, others, G["near"])
    if near < 1:
        raise SceneError(f"no other part rests within {G['near']} m of the goal")
    t = M["table"]
    chk = no_clean_path(fs, fg, others, {"x": t["x"], "y": t["y"]}, B["grid"], B["margin"])
    if not chk["ok"]:
        raise SceneError(f"the settled scene fails the no-clean-path check: {chk['reason']}")
    return {"start": {"x": float(ref[0]), "y": float(ref[1]), "yaw": yaw}, "dist_m": round(dist, 6),
            "dyaw_rad": round(dyaw, 6), "sym": sym, "parts": len(poses), "pile": int(P.get("pile", 0)), "near": near,
            "radius": chk["radius"]}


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
    them has seed0's tier (`tier_for(seed0)`)."""
    gen = generate_fn or generate
    extra = {} if bundle is None else {"bundle": assets.resolve(bundle)}
    draw = {**(draw or {}), "tier": tier_for(int(seed0), draw)}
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
