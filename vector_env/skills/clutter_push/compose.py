"""A clutter-push scene from its settings and seed: the cell (robot, open table), 4, 8 or 12 parts lying flat on the
table, the target among them and its goal pose, shown by a marker that does not collide."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path

import mujoco
import numpy as np

from . import library as parts_index
from .assets import bundle_dir
from .settings import cell_config, part_lists


class SceneError(ValueError):
    pass


def config() -> dict:
    return cell_config()


@lru_cache(None)
def _library(bundle: str) -> dict:
    return json.loads((Path(bundle) / "library.json").read_text())


def library(bundle: Path | None = None) -> dict:
    return _library(str(bundle or bundle_dir()))


def bundle_hash(bundle: Path | None = None) -> str:
    return json.loads((Path(bundle or bundle_dir()) / "manifest.json").read_text())["bundle"]


def asset(aid: str, bundle: Path | None = None) -> dict | None:
    return parts_index.get(Path(bundle or bundle_dir()), aid)


def _yaw_quat(yaw: float) -> list[float]:
    return [math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)]


def _rz(yaw: float) -> np.ndarray:
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def _quat(R: np.ndarray) -> list[float]:
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(R, float).reshape(-1))
    return [float(v) for v in q]


JOINT_RANGE = [(-6.28319, 6.28319)] * 2 + [(-3.1415, 3.1415)] + [(-6.28319, 6.28319)] * 3
HOME_Q = [2.8197, -1.8488, 1.7888, -1.5108, -1.5708, -1.8927]

CONTROL_KEYS = ("max_joint_speed",)
PLACE_KEYS = ("region", "area", "reach", "edge", "spacing", "tries")
GOAL_KEYS = ("min_dist", "clear", "tries")
FACES = ("up", "down")


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _pair(x) -> bool:
    return isinstance(x, (list, tuple)) and len(x) == 2 and all(_num(y) for y in x) and x[0] <= x[1]


def control_settings(v) -> dict | None:
    """A scene's `control` settings (merged over config.yaml's `control`): only `max_joint_speed`, rad/s, one number
    above 0 for every arm joint or 6 of them. None or an empty object gives None (the config as it is)."""
    if v is None or v == {}:
        return None
    if not isinstance(v, dict) or set(v) - set(CONTROL_KEYS):
        raise SceneError(f"control may only hold {', '.join(CONTROL_KEYS)}")
    s = v.get("max_joint_speed")
    if s is None:
        return None
    vals = s if isinstance(s, list) else [s]
    if len(vals) != (6 if isinstance(s, list) else 1) or not all(_num(x) and x > 0 for x in vals):
        raise SceneError("control.max_joint_speed must be a number above 0 or 6 of them (rad/s)")
    return {"max_joint_speed": [float(x) for x in s] if isinstance(s, list) else float(s)}


def rule_settings(v) -> dict | None:
    """A scene's `rules` settings, merged over config.yaml's `rules`: only its keys, each a finite number (pinch_cos
    in [-1, 1], the others at least 0)."""
    if v is None or v == {}:
        return None
    keys = set(config()["rules"])
    if not isinstance(v, dict) or set(v) - keys:
        raise SceneError(f"rules may only hold {', '.join(sorted(keys))}")
    out = {}
    for k, x in sorted(v.items()):
        if not _num(x) or (k == "pinch_cos" and not -1 <= x <= 1) or (k != "pinch_cos" and x < 0):
            raise SceneError(f"rules.{k} must be a number" + (" in [-1, 1]" if k == "pinch_cos" else " of at least 0"))
        out[k] = float(x)
    return out


def place_settings(v) -> dict:
    """Where the parts, the target's start and its goal may be (`place`) and the goal's constraints (`goal`)."""
    if not isinstance(v, dict) or set(v) != {"place", "goal"}:
        raise SceneError("push must be {place, goal}")
    p, g = v["place"], v["goal"]
    if not isinstance(p, dict) or set(p) != set(PLACE_KEYS):
        raise SceneError(f"push.place must hold {', '.join(PLACE_KEYS)}")
    if not isinstance(g, dict) or set(g) != set(GOAL_KEYS):
        raise SceneError(f"push.goal must hold {', '.join(GOAL_KEYS)}")
    for k in ("region", "area"):
        if not isinstance(p[k], dict) or set(p[k]) != {"x", "y"} or not (_pair(p[k]["x"]) and _pair(p[k]["y"])):
            raise SceneError(f"push.place.{k} must be {{x: [lo, hi], y: [lo, hi]}} (m)")
    if not _pair(p["reach"]):
        raise SceneError("push.place.reach must be [lo, hi] (m)")
    for k in ("edge", "spacing"):
        if not _num(p[k]) or p[k] < 0:
            raise SceneError(f"push.place.{k} must be a number of at least 0")
    for k in ("min_dist", "clear"):
        if not _num(g[k]) or g[k] < 0:
            raise SceneError(f"push.goal.{k} must be a number of at least 0")
    for where, x in (("push.place.tries", p["tries"]), ("push.goal.tries", g["tries"])):
        if not isinstance(x, int) or isinstance(x, bool) or not 1 <= x <= 10000:
            raise SceneError(f"{where} must be a whole number 1-10000")
    box = lambda b: {"x": [float(v) for v in b["x"]], "y": [float(v) for v in b["y"]]}  # noqa: E731
    return {"place": {"region": box(p["region"]), "area": box(p["area"]), "reach": [float(v) for v in p["reach"]],
                      "edge": float(p["edge"]), "spacing": float(p["spacing"]), "tries": int(p["tries"])},
            "goal": {"min_dist": float(g["min_dist"]), "clear": float(g["clear"]), "tries": int(g["tries"])}}


def validate(settings: dict, cfg: dict, bundle: Path) -> tuple[dict, list[dict]]:
    """The settings, checked: `parts` (a list of {id, face}; the first is the target and must be on the target list
    lying on that face), `robot_q`, `push`, and optionally `control` and `rules`."""
    if not isinstance(settings, dict):
        raise SceneError("settings must be an object")
    L = cfg["limits"]
    parts = settings.get("parts")
    if not isinstance(parts, list) or not parts or not all(
            isinstance(p, dict) and set(p) == {"id", "face"} and isinstance(p["id"], str) and p["face"] in FACES
            for p in parts):
        raise SceneError("parts must be a list of {id, face} (face up or down; the first part is the target)")
    if not L["parts_total"][0] <= len(parts) <= L["parts_total"][1]:
        raise SceneError(f"{L['parts_total'][0]}-{L['parts_total'][1]} parts in total (is {len(parts)})")
    rows = []
    for p in parts:
        r = asset(p["id"], bundle)
        if r is None:
            raise SceneError(f"unknown part {p['id']!r}")
        rows.append(r)
    t = parts[0]
    if t["face"] not in part_lists()["targets"].get(t["id"], {}):
        raise SceneError(f"{t['id']} lying {t['face']} is not on the target list")
    q = settings.get("robot_q") or list(HOME_Q)
    if len(q) != 6:
        raise SceneError("robot_q needs 6 joint angles")
    m = float(L["robot_q_margin"])
    for k, (v, (lo, hi)) in enumerate(zip(q, JOINT_RANGE)):
        if not lo + m <= float(v) <= hi - m:
            raise SceneError(f"robot joint {k + 1} must be within [{lo + m:.2f}, {hi - m:.2f}] rad")
    st = {"parts": [{"id": p["id"], "face": p["face"]} for p in parts], "robot_q": [float(v) for v in q],
          "push": place_settings(settings.get("push"))}
    ctl = control_settings(settings.get("control"))
    if ctl:
        st["control"] = ctl
    rl = rule_settings(settings.get("rules"))
    if rl:
        st["rules"] = rl
    return st, rows


def hull_pieces(m, geoms) -> list[np.ndarray]:
    """The vertices of a part's collision hulls (as compiled, convex), in its body frame, one array per hull."""
    V = []
    for g in geoms:
        mid = int(m.geom_dataid[g])
        a, n = int(m.mesh_vertadr[mid]), int(m.mesh_vertnum[mid])
        pts = m.mesh_vert[a:a + n].astype(float)
        ga = int(m.mesh_graphadr[mid])
        if ga >= 0:
            nv = int(m.mesh_graph[ga])
            pts = pts[m.mesh_graph[ga + 2 + nv:ga + 2 + 2 * nv]]
        R = np.zeros(9)
        mujoco.mju_quat2Mat(R, m.geom_quat[g])
        V.append(pts @ R.reshape(3, 3).T + m.geom_pos[g])
    return V


def flat(verts: np.ndarray, face: str, yaw: float) -> dict:
    """A part lying flat: its smallest extent vertical, face `up` or `down`, turned by `yaw` about the vertical.
    `R` (body to world), `z0` (its origin's height over the surface it lies on), `c` (the centre of its box, relative
    to the origin, world axes), `r` (the footprint's bounding radius around c), `axis` and `up` (body frame: the axis
    whose direction is its yaw, the axis that points up) and `ref` (c in the body frame)."""
    A = np.asarray(verts, float)
    k = int(np.argmin(A.max(0) - A.min(0)))
    e = np.eye(3)
    zb = (1.0 if face == "up" else -1.0) * e[k]
    xb = e[(k + 1) % 3]
    R = _rz(yaw) @ np.stack([xb, np.cross(zb, xb), zb])
    W = A @ R.T
    lo, hi = W.min(0), W.max(0)
    c = (lo + hi) / 2
    return {"R": R, "z0": float(-lo[2]), "c": c, "r": float(np.linalg.norm(W[:, :2] - c[:2], axis=1).max()),
            "axis": xb, "up": zb, "yaw": float(yaw), "ref": R.T @ c}


def footprint(verts: np.ndarray, R: np.ndarray, pos) -> np.ndarray:
    """The convex footprint (xy, world, counter-clockwise) of a part's hull vertices `verts` (body frame) at
    rotation R and position pos."""
    from scipy.spatial import ConvexHull
    P = (verts @ np.asarray(R).T)[:, :2] + np.asarray(pos, float)[:2]
    return P[ConvexHull(P).vertices]


def gap(A: np.ndarray, B: np.ndarray) -> float:
    """A lower bound of the distance between two convex polygons: the largest gap between their projections on the
    edge normals of both (negative when they overlap)."""
    best = -math.inf
    for poly in (A, B):
        E = np.roll(poly, -1, axis=0) - poly
        N = np.stack([E[:, 1], -E[:, 0]], 1)
        L = np.linalg.norm(N, axis=1)
        N = N[L > 1e-12] / L[L > 1e-12, None]
        pa, pb = A @ N.T, B @ N.T
        g = np.maximum(pb.min(0) - pa.max(0), pa.min(0) - pb.max(0))
        best = max(best, float(g.max()))
    return best


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


class _Table:
    def __init__(self, cfg: dict, place: dict):
        T = cfg["cell"]["table"]
        self.x, self.y, self.z = T["x"], T["y"], float(T["top"])
        self.place = place

    def fits(self, poly: np.ndarray, centre) -> bool:
        """The footprint keeps `edge` from the table's sides, its centre is inside `area` and within `reach`."""
        P, e = self.place, self.place["edge"]
        cx, cy = float(centre[0]), float(centre[1])
        if not (P["area"]["x"][0] <= cx <= P["area"]["x"][1] and P["area"]["y"][0] <= cy <= P["area"]["y"][1]):
            return False
        if not P["reach"][0] <= math.hypot(cx, cy) <= P["reach"][1]:
            return False
        lo, hi = poly.min(0), poly.max(0)
        return lo[0] >= self.x[0] + e and hi[0] <= self.x[1] - e and lo[1] >= self.y[0] + e and hi[1] <= self.y[1] - e


def _pose(f: dict, x: float, y: float, z: float) -> list[float]:
    return [x - float(f["c"][0]), y - float(f["c"][1]), z + f["z0"]]


def _layout(st: dict, verts: list[np.ndarray], cfg: dict, seed: int) -> tuple[list[dict], dict]:
    """Where everything lies: the target, flat on its face, at a random spot in `region` and a random yaw; its goal (the
    footprint centre and yaw, any yaw) in `area`, at least `min_dist` from the start; then every other part, flat on
    its face, largest first, at a random spot in `area` and a random yaw, its footprint `spacing` from every other one
    and `clear` of the goal's. Every footprint keeps `edge` from the table's sides and every centre is within `reach` of
    the robot base axis."""
    P, G = st["push"]["place"], st["push"]["goal"]
    table = _Table(cfg, P)
    z = table.z + float(cfg["fill"]["lift_gap"])
    faces = [p["face"] for p in st["parts"]]
    rng = np.random.default_rng([int(seed), 0x7AB1E])
    placed: list[dict] = []
    for _ in range(int(P["tries"])):
        f = flat(verts[0], faces[0], float(rng.uniform(-math.pi, math.pi)))
        c = [float(rng.uniform(*P["region"]["x"])), float(rng.uniform(*P["region"]["y"]))]
        pos = _pose(f, c[0], c[1], z)
        fp = footprint(verts[0], f["R"], pos)
        if table.fits(fp, c):
            placed.append({"i": 0, "x": c[0], "y": c[1], "f": f, "pos": pos, "poly": fp})
            break
    else:
        raise SceneError("the target finds no start in the region")
    s0 = placed[0]
    fT = s0["f"]
    for _ in range(int(G["tries"])):
        gx, gy = float(rng.uniform(*P["area"]["x"])), float(rng.uniform(*P["area"]["y"]))
        dyaw = float(rng.uniform(-math.pi, math.pi))
        if math.hypot(gx - s0["x"], gy - s0["y"]) < G["min_dist"]:
            continue
        Rg = _rz(dyaw) @ fT["R"]
        rc = Rg @ fT["ref"]
        gpos = [gx - float(rc[0]), gy - float(rc[1]), s0["pos"][2]]
        fg = footprint(verts[0], Rg, gpos)
        if table.fits(fg, [gx, gy]):
            break
    else:
        raise SceneError("no goal for the target meets the goal constraints")
    gyaw = _wrap(fT["yaw"] + dyaw)
    goal = {"x": gx, "y": gy, "yaw": gyaw, "R": Rg, "pos": gpos, "poly": fg}
    sp, rT = float(P["spacing"]), fT["r"]
    rad = [flat(v, fc, 0.0)["r"] for v, fc in zip(verts, faces)]
    for i in sorted(range(1, len(verts)), key=lambda i: (-rad[i], i)):
        spot = None
        for _ in range(int(P["tries"])):
            f = flat(verts[i], faces[i], float(rng.uniform(-math.pi, math.pi)))
            c = [float(rng.uniform(*P["area"]["x"])), float(rng.uniform(*P["area"]["y"]))]
            near = [q for q in placed if math.hypot(c[0] - q["x"], c[1] - q["y"]) < f["r"] + q["f"]["r"] + sp]
            far_goal = math.hypot(c[0] - gx, c[1] - gy) >= f["r"] + rT + G["clear"]
            pos = _pose(f, c[0], c[1], z)
            fp = footprint(verts[i], f["R"], pos)
            if not table.fits(fp, c) or any(gap(fp, q["poly"]) < sp for q in near):
                continue
            if not far_goal and gap(fp, fg) < G["clear"]:
                continue
            spot = {"i": i, "x": c[0], "y": c[1], "f": f, "pos": pos, "poly": fp}
            break
        if spot is None:
            raise SceneError(f"{len(verts)} parts of these sizes do not fit on the table")
        placed.append(spot)
    return sorted(placed, key=lambda p: p["i"]), goal


def compose(settings: dict, seed: int, bundle: Path | None = None, marker: bool = True) -> dict:
    """The scene before it settles: {xml, meta, settings, layout}. `marker=False` leaves the goal marker out (tests)."""
    bundle = Path(bundle or bundle_dir()).resolve()
    lib, cfg = library(bundle), copy.deepcopy(config())
    st, rows = validate(settings, cfg, bundle)
    if st.get("control"):
        cfg["control"] = {**cfg["control"], **st["control"]}
    if st.get("rules"):
        cfg["rules"] = {**cfg["rules"], **st["rules"]}
    P, C = cfg["physics"], cfg["cell"]

    spec = mujoco.MjSpec.from_string((bundle / lib["robot"]["xml"]).read_text())
    spec.meshdir = str(bundle) + "/"
    spec.modelname = "vector_cell"
    set_options(spec, P)
    spec.visual.global_.offwidth = 640
    spec.visual.global_.offheight = 480
    G = mujoco.mjtGeom
    w = spec.worldbody
    add_table(spec, C)
    w.add_light(pos=[0.5, 0, 3.0], dir=[0, 0, -1], diffuse=[0.7, 0.7, 0.7])
    meshes, file_sha = add_meshes(spec, rows, P)
    pk = C["park"]
    for i, r in enumerate(rows):
        b = w.add_body(name=f"part{i}", pos=[pk["x"] - pk["dx"] * i, 0.0, pk["z"]], gravcomp=1.0)
        part_body(b, i, r, meshes[r["files"]["ray"]], P)

    model = spec.compile()
    part_rows = _part_rows(model, rows)
    verts = [np.concatenate(hull_pieces(model, p["hull_geoms"])) for p in part_rows]
    placed, goal = _layout(st, verts, cfg, seed)
    gq = _quat(goal["R"])
    if marker:
        mb = w.add_body(name="goal", pos=goal["pos"], quat=gq)
        mb.add_geom(name="goal_marker", type=G.mjGEOM_MESH, meshname=f"{meshes[rows[0]['files']['ray']]}_ray",
                    group=1, contype=0, conaffinity=0, mass=0, rgba=[0.15, 0.75, 0.35, 0.35])
        model = spec.compile()
    files = sorted({m.file for m in spec.meshes})
    xml = spec.to_xml().replace(f' meshdir="{spec.meshdir}"', "")
    fT, t = placed[0]["f"], st["parts"][0]
    push = {"target": 0, "type": t["id"], "ref": [float(v) for v in fT["ref"]], "axis": [float(v) for v in fT["axis"]],
            "up": [float(v) for v in fT["up"]], "sym": int(part_lists()["targets"][t["id"]][t["face"]]),
            "radius": float(fT["r"]),
            "goal": {"x": goal["x"], "y": goal["y"], "yaw": goal["yaw"], "cos": math.cos(goal["yaw"]),
                     "sin": math.sin(goal["yaw"]), "pos": [float(v) for v in goal["pos"]], "quat": gq}}
    meta = _meta(model, st, rows, cfg, lib, seed, placed, push, part_rows)
    meta.update(bundle=bundle_hash(bundle), counts=_counts(st["parts"]), files=files, file_sha256=file_sha,
                xml_sha256=hashlib.sha256(xml.encode()).hexdigest())
    lay = [{"i": p["i"], "ref": [float(v) for v in p["f"]["ref"]], "r": p["f"]["r"], "verts": verts[p["i"]]}
           for p in placed]
    return {"xml": xml, "meta": meta, "settings": st, "layout": lay}


def set_options(spec, P: dict) -> None:
    o = spec.option
    o.timestep = P["timestep"]
    o.integrator = getattr(mujoco.mjtIntegrator, f"mjINT_{P['integrator'].upper()}")
    o.cone = getattr(mujoco.mjtCone, f"mjCONE_{P['cone'].upper()}")
    o.impratio = P["impratio"]
    o.iterations = P["iterations"]
    o.ls_iterations = P["ls_iterations"]
    o.noslip_iterations = int(P.get("noslip_iterations", 0))


def add_table(spec, C: dict) -> None:
    """The open table (a box, its top at `top`) and the floor under it."""
    G, w, T = mujoco.mjtGeom, spec.worldbody, C["table"]
    tx, ty, th = T["x"], T["y"], float(T["thickness"])
    w.add_geom(name="table", type=G.mjGEOM_BOX, size=[(tx[1] - tx[0]) / 2, (ty[1] - ty[0]) / 2, th / 2],
               pos=[(tx[0] + tx[1]) / 2, (ty[0] + ty[1]) / 2, float(T["top"]) - th / 2], rgba=[0.55, 0.55, 0.56, 1])
    w.add_geom(name="floor", type=G.mjGEOM_PLANE, size=[3, 3, 0.1], pos=[0.4, 0.0, float(C["floor_z"])],
               rgba=[0.2, 0.2, 0.22, 1])


def add_meshes(spec, rows: list[dict], P: dict) -> tuple[dict, dict]:
    meshes, file_sha = {}, {}
    for r in rows:
        f = r["files"]
        if f["ray"] in meshes:
            continue
        g = meshes[f["ray"]] = f"m{len(meshes)}"
        spec.add_mesh(name=f"{g}_ray", file=f["ray"])
        for k, hf in enumerate(f["hulls"]):
            spec.add_mesh(name=f"{g}_hull{k}", file=hf, maxhullvert=int(P["maxhullvert"]))
        sha = r.get("sha256") or {}
        if sha:
            file_sha[f["ray"]] = sha["ray"]
            file_sha.update(zip(f["hulls"], sha["hulls"]))
    return meshes, file_sha


def _counts(parts: list[dict]) -> dict:
    out: dict[str, int] = {}
    for p in parts:
        out[p["id"]] = out.get(p["id"], 0) + 1
    return dict(sorted(out.items()))


def part_body(b, i, p, g, P) -> None:
    ws = float(P["friction_static_weight"])
    mu = ws * float(p["mu_static"]) + (1.0 - ws) * float(p["mu_dynamic"])
    b.add_freejoint(name=f"part{i}_free")
    b.explicitinertial = True
    i_min = float(p["mass"]) * float(P.get("min_inertia_radius", 0.006)) ** 2
    b.mass, b.ipos, b.iquat = p["mass"], p["com"], p["inertia_quat"]
    b.inertia = [max(float(v), i_min) for v in p["inertia"]]
    G = mujoco.mjtGeom
    b.add_geom(name=f"part{i}_ray", type=G.mjGEOM_MESH, meshname=f"{g}_ray", group=2, contype=0,
               conaffinity=0, mass=0, rgba=[0.7, 0.7, 0.7, 1])
    for k in range(p["hulls"]):
        b.add_geom(name=f"part{i}_hull{k}", type=G.mjGEOM_MESH, meshname=f"{g}_hull{k}", group=3, contype=1,
                   conaffinity=1, mass=0, condim=int(P["part_condim"]), priority=int(P["part_priority"]),
                   friction=[mu, 0.005, 0.0001], solref=P["part_solref"], solimp=P["part_solimp"])


def _id(m, kind, name) -> int:
    i = mujoco.mj_name2id(m, kind, name)
    if i < 0:
        raise KeyError(name)
    return int(i)


def _part_rows(m, rows) -> list[dict]:
    O = mujoco.mjtObj
    out = []
    for i, r in enumerate(rows):
        b = _id(m, O.mjOBJ_BODY, f"part{i}")
        j = int(m.body_jntadr[b])
        out.append({"i": i, "type": r["id"], "body": b, "qpos": int(m.jnt_qposadr[j]), "dof": int(m.jnt_dofadr[j]),
                    "ray_geom": _id(m, O.mjOBJ_GEOM, f"part{i}_ray"),
                    "hull_geoms": [_id(m, O.mjOBJ_GEOM, f"part{i}_hull{k}") for k in range(r["hulls"])],
                    "radius": r["radius"]})
    return out


def _meta(m, st, rows, cfg, lib, seed, placed, push, part_rows) -> dict:
    O = mujoco.mjtObj
    R = lib["robot"]
    arm_j = [_id(m, O.mjOBJ_JOINT, n) for n in R["arm_joints"]]
    arm_act = [int(np.flatnonzero((m.actuator_trntype == 0) & (m.actuator_trnid[:, 0] == j))[0]) for j in arm_j]
    grip_act = _id(m, O.mjOBJ_ACTUATOR, R["gripper_actuator"])
    grip_bodies = set()
    gb = _id(m, O.mjOBJ_BODY, R["gripper_base"])
    for b in range(m.nbody):
        a = b
        while a > 0 and a != gb:
            a = int(m.body_parentid[a])
        if a == gb:
            grip_bodies.add(b)
    pad = {side: [_id(m, O.mjOBJ_BODY, n) for n in names] for side, names in R["pads"].items()}
    robot_bodies = [b for b in range(1, m.nbody) if not m.body(b).name.startswith(("part", "goal"))]
    nsub = int(round(1.0 / cfg["control"]["hz"] / cfg["physics"]["timestep"]))
    F, T = cfg["fill"], cfg["cell"]["table"]
    spawns = [{"part": int(p["i"]), "pos": [float(v) for v in p["pos"]], "quat": _quat(p["f"]["R"])} for p in placed]
    return {
        "format": "vector-scene/1", "skill": "clutter-push", "seed": int(seed), "settings": st,
        "nq": int(m.nq), "nv": int(m.nv), "nu": int(m.nu), "nbody": int(m.nbody), "ngeom": int(m.ngeom),
        "substeps": nsub, "tick_s": nsub * float(m.opt.timestep),
        "robot": {"arm_joints_qpos": [int(m.jnt_qposadr[j]) for j in arm_j], "arm_dofs": [int(m.jnt_dofadr[j]) for j in arm_j],
                  "arm_actuators": arm_act, "gripper_actuator": grip_act,
                  "driver_qpos": int(m.jnt_qposadr[_id(m, O.mjOBJ_JOINT, R["driver_joint"])]),
                  "tcp_site": _id(m, O.mjOBJ_SITE, R["tcp_site"]),
                  "joint_range": [m.jnt_range[j].tolist() for j in arm_j],
                  "gripper_bodies": sorted(grip_bodies), "robot_bodies": robot_bodies,
                  "pad_left": pad["left"], "pad_right": pad["right"], "q0": st["robot_q"]},
        "table": {"x": list(T["x"]), "y": list(T["y"]), "z": float(T["top"]), "thickness": float(T["thickness"]),
                  "floor_z": float(cfg["cell"]["floor_z"])},
        "parts": part_rows,
        "part_types": {r["id"]: _part_type(r) for r in rows},
        "fill": {"mode": "place", "spawns": spawns, "settle_max_ticks": F["settle_max_ticks"],
                 "rest_speed": F["rest_speed"], "rest_ticks": F["rest_ticks"]},
        "push": push,
        "config": {k: copy.deepcopy(cfg[k]) for k in ("physics", "control", "fill", "rules", "cell")},
    }


def _part_type(r: dict) -> dict:
    return {"label": r["label"], "source": r["source"], "class": r.get("class"), "material": r.get("material"),
            "surface": r.get("surface"), "visual": r["files"]["visual"], "visual_offset": r.get("visual_offset") or [0, 0, 0],
            "thumb": r.get("thumb"), "look": r.get("look"), "extents": r["extents_m"], "mass": r["mass"]}
