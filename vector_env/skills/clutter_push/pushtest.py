"""The push test: which library parts may be the target of a clutter-push scene, and which may stand around it.

Every candidate target (config.yaml `push_test.target`: chunky parts, one per unit) is laid flat on the table, on each
face in turn, and pushed by a box the size of the closed gripper's fingers: straight from four sides at its centre
height, and off-centre from two sides to turn it. A face passes when the part rests still before the pushes and every
push moves it as pushed: it stays on that face, does not rise, moves along the push (straight) or turns the way the
push turns it (off-centre) without spinning away, and stops soon after the finger leaves. A part whose footprint looks
the same at every yaw (round) cannot show its yaw and is left out. Candidate clutter parts (`push_test.clutter`) only
have to rest still on a face.

The result is parts.json next to this file: `targets` (id -> {face: symmetry order}) and `clutter` (class -> id ->
faces). Scenes draw only from it, so the same file gives the same scenes.

    python -m vector_env.skills.clutter_push.pushtest [--bundle DIR] [--workers N] [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mujoco
import numpy as np

from . import assets
from .compose import add_meshes, add_table, asset, flat, footprint, hull_pieces, part_body, set_options, _rz, _wrap
from .settings import HERE, cell_config

FORMAT = "vector-parts/1"
STRAIGHT = ((1, 0), (-1, 0), (0, 1), (0, -1))
TURNS = (((1, 0), 1), ((0, 1), -1))


def candidates(bundle: Path, sel: dict) -> list[tuple[str, str]]:
    """(id, class) of the parts whose largest side is within `size_mm`, smallest side at least `thin_mm`, middle side
    at least `mid_share` of the largest and mass within `mass` (kg): the first id of each unit, sorted by id."""
    con = sqlite3.connect(f"file:{Path(bundle) / 'library' / 'index.sqlite'}?mode=ro", uri=True)
    seen, out = set(), []
    for aid, unit, cls, ext, mass in con.execute(
            "select id, unit, class, json_extract(row, '$.extents_m'), mass from assets order by id"):
        e = sorted(float(v) * 1000 for v in json.loads(ext))
        if not (sel["size_mm"][0] <= e[2] <= sel["size_mm"][1] and e[0] >= sel["thin_mm"]
                and e[1] >= sel["mid_share"] * e[2] and sel["mass"][0] <= float(mass) <= sel["mass"][1]):
            continue
        if unit in seen:
            continue
        seen.add(unit)
        out.append((aid, cls or "other"))
    con.close()
    return out


def _heights(m, d, X: np.ndarray, z: float) -> tuple[np.ndarray, np.ndarray]:
    """The top and bottom of the part's full mesh (geom group 2) over the world xy points X, by rays straight down
    from z and straight up from -z (nan where a ray misses)."""
    gg = np.array([0, 0, 1, 0, 0, 0], np.uint8)
    gid = np.zeros(1, np.int32)
    top, bot = np.full(len(X), np.nan), np.full(len(X), np.nan)
    for k, (x, y) in enumerate(X):
        t = mujoco.mj_ray(m, d, np.array([x, y, z]), np.array([0.0, 0.0, -1.0]), gg, 1, -1, gid)
        if t >= 0:
            top[k] = z - t
            tb = mujoco.mj_ray(m, d, np.array([x, y, -z]), np.array([0.0, 0.0, 1.0]), gg, 1, -1, gid)
            bot[k] = -z + tb if tb >= 0 else np.nan
    return top, bot


def symmetry(m, d, centre, radius: float, S: dict) -> tuple[int, bool]:
    """The symmetry of a part as it lies: the largest order 4, 6 or 2 under which it matches itself turned about the
    vertical axis through `centre` (1: none), and whether it is round (it matches itself turned by 45 and by 30
    degrees). Its top and bottom surfaces are sampled by rays on a grid of `grid` m; two shapes match when they agree
    within `sym_dz` on all but `sym_share` of the points either one covers."""
    h = float(S["grid"])
    r = np.arange(-radius, radius + h, h)
    G = np.stack(np.meshgrid(r, r), -1).reshape(-1, 2)
    G = G[np.hypot(G[:, 0], G[:, 1]) <= radius]
    c = np.asarray(centre, float)[:2]
    t0, b0 = _heights(m, d, G + c, 1.0)
    tol, share = float(S["sym_dz"]), float(S["sym_share"])

    def match(theta: float) -> bool:
        R = np.array([[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]])
        t, b = _heights(m, d, G @ R.T + c, 1.0)
        cover = np.isfinite(t) | np.isfinite(t0)
        same = np.isfinite(t) & np.isfinite(t0) & (np.abs(t - t0) <= tol) & (np.abs(b - b0) <= tol)
        return cover.any() and 1.0 - float(same.sum()) / float(cover.sum()) <= share
    m2, m4, m6 = match(math.pi), match(math.pi / 2), match(math.pi / 3)
    rnd = (match(math.pi / 4) and match(math.pi / 6)) or (m4 and m6)
    return (4 if m4 else 6 if m6 and m2 else 2 if m2 else 1), bool(rnd)


class Bench:
    """One part on the open table and a finger (a box moved by position only) that pushes it."""

    def __init__(self, bundle: Path, row: dict, cfg: dict):
        P, C, T = cfg["physics"], cfg["cell"], cfg["push_test"]
        self.cfg, self.T = cfg, T
        spec = mujoco.MjSpec()
        spec.meshdir = str(bundle) + "/"
        set_options(spec, P)
        add_table(spec, C)
        meshes, _ = add_meshes(spec, [row], P)
        b = spec.worldbody.add_body(name="part0", pos=[0.0, 0.0, 1.0])
        part_body(b, 0, row, meshes[row["files"]["ray"]], P)
        fb = spec.worldbody.add_body(name="finger", mocap=True, pos=[0.0, 0.0, 2.0])
        fb.add_geom(name="finger", type=mujoco.mjtGeom.mjGEOM_BOX, size=T["finger"], condim=4,
                    friction=[float(T["finger_friction"]), 0.005, 0.0001])
        self.m = m = spec.compile()
        self.d = mujoco.MjData(m)
        bid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "part0")
        j = int(m.body_jntadr[bid])
        self.body, self.qa, self.da = bid, int(m.jnt_qposadr[j]), int(m.jnt_dofadr[j])
        geoms = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"part0_hull{k}") for k in range(row["hulls"])]
        self.pieces = hull_pieces(m, geoms)
        self.verts = np.concatenate(self.pieces)
        T0 = C["table"]
        self.centre = [(T0["x"][0] + T0["x"][1]) / 2, (T0["y"][0] + T0["y"][1]) / 2]
        self.top = float(T0["top"])

    def _R(self) -> np.ndarray:
        return self.d.xmat[self.body].reshape(3, 3).copy()

    def _state(self, f: dict) -> dict:
        R = self._R()
        c = self.d.xpos[self.body] + R @ f["ref"]
        ax = R @ f["axis"]
        v = self.d.qvel[self.da:self.da + 6]
        return {"c": c.copy(), "yaw": math.atan2(float(ax[1]), float(ax[0])), "tilt": math.acos(min(1.0, float((R @ f["up"])[2]))),
                "z": float(self.d.xipos[self.body][2]), "v": float(np.linalg.norm(v[:3])), "w": float(np.linalg.norm(v[3:]))}

    def _step(self, n: int) -> bool:
        for _ in range(n):
            mujoco.mj_step(self.m, self.d)
        return bool(np.isfinite(self.d.qpos).all()) and self.d.warning[mujoco.mjtWarning.mjWARN_BADQACC].number == 0

    def lay(self, face: str) -> tuple[dict | None, dict | None, str | None]:
        """The part laid flat on `face` and left to settle; (its flat pose, the settled state, why it fails or None)."""
        m, d, T = self.m, self.d, self.T
        mujoco.mj_resetData(m, d)
        f = flat(self.verts, face, 0.0)
        pos = [self.centre[0] - f["c"][0], self.centre[1] - f["c"][1], self.top + f["z0"] + float(self.cfg["fill"]["lift_gap"])]
        q = np.zeros(4)
        mujoco.mju_mat2Quat(q, f["R"].reshape(-1))
        d.qpos[self.qa:self.qa + 3], d.qpos[self.qa + 3:self.qa + 7] = pos, q
        d.mocap_pos[0] = [0.0, 0.0, 2.0]
        dt = float(m.opt.timestep)
        n, last = int(round(T["settle_s"] / dt)), int(round(0.5 / dt))
        if not self._step(n - last):
            return f, None, "physics"
        vmax = wmax = 0.0
        for _ in range(last):
            if not self._step(1):
                return f, None, "physics"
            s = self._state(f)
            vmax, wmax = max(vmax, s["v"]), max(wmax, s["w"])
        s = self._state(f)
        R = T["rest"]
        if s["tilt"] > R["tilt"]:
            return f, s, "tips"
        if vmax > R["speed"] or wmax > R["spin"]:
            return f, s, "jitters"
        return f, s, None

    def push(self, f: dict, s0: dict, u, off: float) -> dict:
        """One push from the settled state: the finger comes along `u` (world, unit) at `off` from the centre line (m,
        to the left of u), pushes `push_m` past first touch, holds, backs off and the part is left alone."""
        m, d, T = self.m, self.d, self.T
        u = np.asarray(u, float)
        n = np.array([-u[1], u[0]])
        poly = footprint(self.verts, self._R(), d.xpos[self.body]) - s0["c"][:2]
        half, across = float((poly @ u).max()), float(np.abs(poly @ n).max())
        fx, fy, fz = T["finger"]
        h = float(np.ptp((self.verts @ self._R().T)[:, 2]))
        z = self.top + max(h / 2, float(T["finger_floor"]) + fz)
        o = off * across
        p0 = s0["c"][:2] - u * (half + T["approach_m"] + fx) + n * o
        yaw = math.atan2(u[1], u[0])
        d.mocap_quat[0] = [math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)]
        dt = float(m.opt.timestep)
        travel = float(T["approach_m"] + T["push_m"])
        steps = int(round(travel / T["speed"] / dt))
        ok, tilt, rise = True, 0.0, 0.0
        for k in range(steps + 1):
            d.mocap_pos[0] = [*(p0 + u * travel * k / steps), z]
            ok = ok and self._step(1)
            s = self._state(f)
            tilt, rise = max(tilt, s["tilt"]), max(rise, s["z"] - s0["z"])
        ok = ok and self._step(int(round(T["hold_s"] / dt)))
        held = self._state(f)
        back = int(round(T["back_m"] / T["speed"] / dt))
        for k in range(back + 1):
            d.mocap_pos[0] = [*(p0 + u * (travel - T["back_m"] * k / back)), z]
            ok = ok and self._step(1)
            s = self._state(f)
            tilt, rise = max(tilt, s["tilt"]), max(rise, s["z"] - s0["z"])
        d.mocap_pos[0] = [0.0, 0.0, 2.0]
        for _ in range(int(round(T["after_s"] / dt))):
            ok = ok and self._step(1)
            s = self._state(f)
            tilt, rise = max(tilt, s["tilt"]), max(rise, s["z"] - s0["z"])
        e = self._state(f)
        dxy = e["c"][:2] - s0["c"][:2]
        moved = float(np.linalg.norm(dxy))
        return {"ok": ok, "tilt": tilt, "tilt_end": e["tilt"], "rise": rise, "moved": moved,
                "along": float(dxy @ u) / moved if moved > 1e-9 else 0.0, "dyaw": _wrap(e["yaw"] - s0["yaw"]),
                "slide": float(np.linalg.norm(e["c"][:2] - held["c"][:2])), "v": e["v"], "w": e["w"]}


def judge(r: dict, turn: int, T: dict) -> str | None:
    """Why one push fails (None: it passes). `turn`: 0 for a straight push, else the sign the yaw must change by."""
    P = T["pass"]
    if not r["ok"]:
        return "physics"
    if r["tilt"] > P["tilt_max"] or r["tilt_end"] > P["tilt_end"]:
        return "tips"
    if r["rise"] > P["rise"]:
        return "rises"
    if r["v"] > P["end_speed"] or r["w"] > P["end_spin"] or r["slide"] > P["slide"]:
        return "slides on"
    if turn == 0:
        if r["moved"] < P["moved"] or r["along"] < math.cos(math.radians(P["dir_deg"])):
            return "goes astray"
        if abs(r["dyaw"]) > P["straight_yaw"]:
            return "spins"
    else:
        if turn * r["dyaw"] < P["turn_yaw"][0]:
            return "does not turn"
        if abs(r["dyaw"]) > P["turn_yaw"][1]:
            return "spins"
    return None


def test_target(bundle: Path, aid: str, cfg: dict | None = None) -> dict:
    """The push test of one candidate target: per face, None (passed, with its symmetry order in `sym`) or why it
    failed, and every push's numbers."""
    cfg = cfg or cell_config()
    T = cfg["push_test"]
    b = Bench(bundle, asset(aid, bundle), cfg)
    out = {"id": aid, "faces": {}, "sym": {}, "pushes": {}}
    for face in ("up", "down"):
        f, s0, why = b.lay(face)
        pushes = []
        if why is None:
            sym, rnd = symmetry(b.m, b.d, s0["c"], f["r"], cfg["shape"])
            if rnd:
                why = "round"
            out["sym"][face] = sym
        if why is None:
            st = mujoco.mj_stateSize(b.m, mujoco.mjtState.mjSTATE_INTEGRATION)
            saved = np.zeros(st)
            mujoco.mj_getState(b.m, b.d, saved, mujoco.mjtState.mjSTATE_INTEGRATION)
            plan = [(u, 0.0, 0) for u in STRAIGHT] + [(u, float(T["turn_offset"]) * sg, -sg) for u, sg in TURNS]
            for u, off, turn in plan:
                mujoco.mj_setState(b.m, b.d, saved, mujoco.mjtState.mjSTATE_INTEGRATION)
                mujoco.mj_forward(b.m, b.d)
                r = b.push(f, s0, u, off)
                r["why"] = judge(r, turn, T)
                pushes.append({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
                if r["why"] and why is None:
                    why = r["why"]
        out["faces"][face] = why
        out["pushes"][face] = pushes
    return out


def test_clutter(bundle: Path, aid: str, cfg: dict | None = None) -> dict:
    """The rest test of one candidate clutter part: per face, None (it rests still) or why it does not."""
    cfg = cfg or cell_config()
    b = Bench(bundle, asset(aid, bundle), cfg)
    return {"id": aid, "faces": {face: b.lay(face)[2] for face in ("up", "down")}}


def _one(job):
    kind, bundle, aid = job
    try:
        return (test_target if kind == "target" else test_clutter)(Path(bundle), aid)
    except Exception as e:  # a part whose model does not compile or whose test breaks does not pass
        return {"id": aid, "faces": {"up": f"error: {e}", "down": f"error: {e}"}}


def run(bundle: Path, workers: int = 1, limit: int | None = None) -> dict:
    cfg = cell_config()
    T = cfg["push_test"]
    tc = candidates(bundle, T["target"])[:limit]
    cc = candidates(bundle, T["clutter"])[:limit]
    jobs = [("target", str(bundle), a) for a, _ in tc] + [("clutter", str(bundle), a) for a, _ in cc]
    if workers > 1:
        with ProcessPoolExecutor(workers) as ex:
            res = list(ex.map(_one, jobs, chunksize=4))
    else:
        res = [_one(j) for j in jobs]
    tr, cr = res[:len(tc)], res[len(tc):]
    targets, why_t = {}, {}
    for r in tr:
        ok = {f: r["sym"][f] for f, w in r["faces"].items() if w is None}
        if ok:
            targets[r["id"]] = ok
        for w in r["faces"].values():
            if w:
                k = w.split(":")[0]
                why_t[k] = why_t.get(k, 0) + 1
    cls = dict(cc)
    clutter: dict[str, dict] = {}
    for r in cr:
        ok = [f for f, w in r["faces"].items() if w is None]
        if ok:
            clutter.setdefault(cls[r["id"]], {})[r["id"]] = ok
    a = assets.info(bundle)
    return {"format": FORMAT, "assets_version": a["version"],
            "test": {k: T[k] for k in sorted(T)},
            "tested": {"targets": len(tc), "target_faces": 2 * len(tc), "clutter": len(cc)},
            "passed": {"targets": len(targets), "target_faces": sum(len(v) for v in targets.values()),
                       "clutter": sum(len(v) for v in clutter.values())},
            "failed_faces": dict(sorted(why_t.items())),
            "targets": dict(sorted(targets.items())),
            "clutter": {k: dict(sorted(v.items())) for k, v in sorted(clutter.items())}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vector_env.skills.clutter_push.pushtest", description=__doc__.split("\n\n")[0])
    ap.add_argument("--bundle", default=None)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--limit", type=int, default=None, help="test only the first N candidates of each kind")
    ap.add_argument("--out", default=str(HERE / "parts.json"))
    a = ap.parse_args(argv)
    doc = run(assets.resolve(a.bundle), a.workers, a.limit)
    Path(a.out).write_text(json.dumps(doc, indent=1, sort_keys=False) + "\n")
    print(json.dumps({k: doc[k] for k in ("tested", "passed", "failed_faces")}), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
