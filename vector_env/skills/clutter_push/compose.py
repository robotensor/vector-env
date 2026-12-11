"""A clutter-push scene from its settings and seed: the cell (robot, table, crate), one layer of parts lying flat on the
crate floor, the target among them and its goal pose, shown by a marker that does not collide."""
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
from .settings import cell_config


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
    return json.loads(((bundle or bundle_dir()) / "manifest.json").read_text())["bundle"]


def asset(aid: str, bundle: Path | None = None) -> dict | None:
    return parts_index.get(Path(bundle or bundle_dir()), aid)


def _yaw_quat(yaw: float) -> list[float]:
    return [math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)]


JOINT_RANGE = [(-6.28319, 6.28319)] * 2 + [(-3.1415, 3.1415)] + [(-6.28319, 6.28319)] * 3
HOME_Q = [2.8197, -1.8488, 1.7888, -1.5108, -1.5708, -1.8927]

CONTROL_KEYS = ("max_joint_speed",)
TARGET_KEYS = ("size_mm", "mid_mm", "thick_mm", "support", "wall_clear", "max_tilt")
GOAL_KEYS = ("min_dist", "min_yaw", "margin", "clear", "reach", "tries")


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


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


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


def push_settings(v) -> dict:
    """The target and goal constraints of a scene (`push`: {target, goal}), each key required."""
    if not isinstance(v, dict) or set(v) != {"target", "goal"}:
        raise SceneError("push must be {target, goal}")
    t, g = v["target"], v["goal"]
    if not isinstance(t, dict) or set(t) != set(TARGET_KEYS):
        raise SceneError(f"push.target must hold {', '.join(TARGET_KEYS)}")
    if not isinstance(g, dict) or set(g) != set(GOAL_KEYS):
        raise SceneError(f"push.goal must hold {', '.join(GOAL_KEYS)}")
    pair = lambda x: isinstance(x, (list, tuple)) and len(x) == 2 and all(_num(y) for y in x) and x[0] <= x[1]  # noqa: E731
    if not (pair(t["size_mm"]) and pair(t["thick_mm"]) and pair(g["reach"])):
        raise SceneError("push.target.size_mm, push.target.thick_mm and push.goal.reach are [lo, hi]")
    for k in ("mid_mm", "support", "wall_clear", "max_tilt"):
        if not _num(t[k]) or t[k] < 0:
            raise SceneError(f"push.target.{k} must be a number of at least 0")
    for k in ("min_dist", "min_yaw", "margin", "clear"):
        if not _num(g[k]) or g[k] < 0:
            raise SceneError(f"push.goal.{k} must be a number of at least 0")
    if not isinstance(g["tries"], int) or isinstance(g["tries"], bool) or not 1 <= g["tries"] <= 10000:
        raise SceneError("push.goal.tries must be a whole number 1-10000")
    return {"target": {k: [float(x) for x in t[k]] if isinstance(t[k], (list, tuple)) else float(t[k]) for k in TARGET_KEYS},
            "goal": {k: int(g[k]) if k == "tries" else [float(x) for x in g[k]] if isinstance(g[k], (list, tuple)) else float(g[k])
                     for k in GOAL_KEYS}}


def validate(settings: dict, lib: dict, cfg: dict, bundle: Path) -> tuple[dict, dict, dict]:
    if not isinstance(settings, dict):
        raise SceneError("settings must be an object")
    L = cfg["limits"]
    crates = {c["id"]: c for c in lib["crates"]}
    crate = crates.get(settings.get("crate"))
    if crate is None:
        raise SceneError(f"unknown crate {settings.get('crate')!r}; choose one of {sorted(crates)}")
    pose = settings.get("crate_pose") or {}
    x, y, yaw = (float(pose.get("x", 0.8)), float(pose.get("y", 0.0)), float(pose.get("yaw_deg", 90.0)))
    if not all(map(math.isfinite, (x, y, yaw))):
        raise SceneError("crate_pose must be numbers")
    ox, oy = crate["outer_half"]
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    T = cfg["cell"]["table"]
    r, bearing = math.hypot(x, y), math.degrees(math.atan2(y, x))
    if not L["crate_r"][0] <= r <= L["crate_r"][1]:
        raise SceneError(f"crate centre must be {L['crate_r'][0]}-{L['crate_r'][1]} m from the robot (is {r:.2f})")
    if abs(bearing) > L["crate_bearing_deg"]:
        raise SceneError(f"crate must be within +-{L['crate_bearing_deg']} deg of the robot's front")
    for sx in (-1, 1):
        for sy in (-1, 1):
            px, py = x + c * sx * ox - s * sy * oy, y + s * sx * ox + c * sy * oy
            if math.hypot(px, py) > L["corner_r_max"]:
                raise SceneError("a crate corner is out of the robot's reach")
            if not (T["x"][0] <= px <= T["x"][1] and T["y"][0] <= py <= T["y"][1]):
                raise SceneError("the crate must stand on the table")
            if math.hypot(px, py) < 0.25:
                raise SceneError("the crate overlaps the robot base")
    parts = settings.get("parts")
    if not isinstance(parts, dict) or not parts:
        raise SceneError("parts must be an object {asset_id: count}")
    counts, rows = {}, {}
    for k, n in sorted(parts.items()):
        if not isinstance(n, int) or isinstance(n, bool) or not L["per_type"][0] <= n <= L["per_type"][1]:
            raise SceneError(f"{k}: {L['per_type'][0]}-{L['per_type'][1]} copies per part")
        r = asset(k, bundle)
        if r is None:
            raise SceneError(f"unknown part {k!r}")
        if n:
            counts[str(k)], rows[str(k)] = n, r
    total = sum(counts.values())
    if not L["parts_total"][0] <= total <= L["parts_total"][1]:
        raise SceneError(f"{L['parts_total'][0]}-{L['parts_total'][1]} parts in total (is {total})")
    q = settings.get("robot_q") or list(HOME_Q)
    if len(q) != 6:
        raise SceneError("robot_q needs 6 joint angles")
    m = float(L["robot_q_margin"])
    for k, (v, (lo, hi)) in enumerate(zip(q, JOINT_RANGE)):
        if not lo + m <= float(v) <= hi - m:
            raise SceneError(f"robot joint {k + 1} must be within [{lo + m:.2f}, {hi - m:.2f}] rad")
    st = {"crate": crate["id"], "crate_pose": {"x": x, "y": y, "yaw_deg": yaw}, "parts": counts,
          "robot_q": [float(v) for v in q], "push": push_settings(settings.get("push"))}
    if settings.get("target_kind") is not None:
        if settings["target_kind"] not in counts:
            raise SceneError("target_kind must be one of the parts")
        st["target_kind"] = settings["target_kind"]
    ctl = control_settings(settings.get("control"))
    if ctl:
        st["control"] = ctl
    rl = rule_settings(settings.get("rules"))
    if rl:
        st["rules"] = rl
    return st, crate, rows


def compose(settings: dict, seed: int, bundle: Path | None = None, marker: bool = True) -> dict:
    """The scene before it settles: {xml, meta, settings}. `marker=False` leaves the goal marker out (tests)."""
    bundle = Path(bundle or bundle_dir()).resolve()
    lib, cfg = library(bundle), copy.deepcopy(config())
    st, crate, rows = validate(settings, lib, cfg, bundle)
    if st.get("control"):
        cfg["control"] = {**cfg["control"], **st["control"]}
    if st.get("rules"):
        cfg["rules"] = {**cfg["rules"], **st["rules"]}
    P, C = cfg["physics"], cfg["cell"]

    spec = mujoco.MjSpec.from_string((bundle / lib["robot"]["xml"]).read_text())
    spec.meshdir = str(bundle) + "/"
    spec.modelname = "vector_cell"
    o = spec.option
    o.timestep = P["timestep"]
    o.integrator = getattr(mujoco.mjtIntegrator, f"mjINT_{P['integrator'].upper()}")
    o.cone = getattr(mujoco.mjtCone, f"mjCONE_{P['cone'].upper()}")
    o.impratio = P["impratio"]
    o.iterations = P["iterations"]
    o.ls_iterations = P["ls_iterations"]
    o.noslip_iterations = int(P.get("noslip_iterations", 0))
    spec.visual.global_.offwidth = 640
    spec.visual.global_.offheight = 480
    G = mujoco.mjtGeom
    w = spec.worldbody
    tx, ty = C["table"]["x"], C["table"]["y"]
    w.add_geom(name="table", type=G.mjGEOM_PLANE, size=[(tx[1] - tx[0]) / 2, (ty[1] - ty[0]) / 2, 0.1],
               pos=[(tx[0] + tx[1]) / 2, (ty[0] + ty[1]) / 2, 0.0], rgba=[0.55, 0.55, 0.56, 1])
    w.add_light(pos=[0.5, 0, 3.0], dir=[0, 0, -1], diffuse=[0.7, 0.7, 0.7])

    cp = st["crate_pose"]
    yaw = math.radians(cp["yaw_deg"])
    (ox, oy), (ix, iy), fz, rz = crate["outer_half"], crate["inner_half"], crate["floor_z"], crate["rim_z"]
    cb = w.add_body(name="crate", pos=[cp["x"], cp["y"], -fz], quat=_yaw_quat(yaw))
    tw_x, tw_y, h = ox - ix, oy - iy, (rz - fz) / 2
    for nm, sz, ps in (("crate_wall_px", [tw_x / 2, oy, h], [ix + tw_x / 2, 0, fz + h]),
                       ("crate_wall_nx", [tw_x / 2, oy, h], [-ix - tw_x / 2, 0, fz + h]),
                       ("crate_wall_py", [ix, tw_y / 2, h], [0, iy + tw_y / 2, fz + h]),
                       ("crate_wall_ny", [ix, tw_y / 2, h], [0, -iy - tw_y / 2, fz + h])):
        cb.add_geom(name=nm, type=G.mjGEOM_BOX, size=sz, pos=ps, rgba=[0.8, 0.7, 0.2, 1])

    meshes, file_sha = {}, {}
    for pid in st["parts"]:
        f = rows[pid]["files"]
        if f["ray"] not in meshes:
            g = meshes[f["ray"]] = f"m{len(meshes)}"
            spec.add_mesh(name=f"{g}_ray", file=f["ray"])
            for k, hf in enumerate(f["hulls"]):
                spec.add_mesh(name=f"{g}_hull{k}", file=hf, maxhullvert=int(P["maxhullvert"]))
        sha = rows[pid].get("sha256") or {}
        if sha:
            file_sha[f["ray"]] = sha["ray"]
            file_sha.update(zip(f["hulls"], sha["hulls"]))
    instances = [pid for pid, n in st["parts"].items() for _ in range(n)]
    pk = C["park"]
    ws = float(P["friction_static_weight"])
    for i, pid in enumerate(instances):
        p = rows[pid]
        mu = ws * float(p["mu_static"]) + (1.0 - ws) * float(p["mu_dynamic"])
        b = w.add_body(name=f"part{i}", pos=[pk["x"] - pk["dx"] * i, 0.0, pk["z"]], gravcomp=1.0)
        _part_body(b, i, p, meshes[p["files"]["ray"]], mu, P, G)

    model = spec.compile()
    part_rows = _part_rows(model, instances, rows)
    placed, flat = _place(model, st, crate, part_rows, cfg, seed)
    push = _push(model, st, crate, part_rows, instances, rows, placed, flat, cfg, seed)
    if marker:
        g = push["goal"]
        mb = w.add_body(name="goal", pos=g["pos"], quat=g["quat"])
        mb.add_geom(name="goal_marker", type=G.mjGEOM_MESH, meshname=f"{meshes[rows[push['type']]['files']['ray']]}_ray",
                    group=1, contype=0, conaffinity=0, mass=0, rgba=[0.15, 0.75, 0.35, 0.35])
        model = spec.compile()
    files = sorted({m.file for m in spec.meshes})
    xml = spec.to_xml().replace(f' meshdir="{spec.meshdir}"', "")
    meta = _meta(model, st, crate, instances, rows, cfg, lib, seed, placed, flat, push)
    meta.update(bundle=bundle_hash(bundle), counts=dict(st["parts"]), files=files, file_sha256=file_sha,
                xml_sha256=hashlib.sha256(xml.encode()).hexdigest())
    return {"xml": xml, "meta": meta, "settings": st, "layout": _layout(placed, flat, part_rows)}


def _part_body(b, i, p, g, mu, P, G) -> None:
    b.add_freejoint(name=f"part{i}_free")
    b.explicitinertial = True
    i_min = float(p["mass"]) * float(P.get("min_inertia_radius", 0.006)) ** 2
    b.mass, b.ipos, b.iquat = p["mass"], p["com"], p["inertia_quat"]
    b.inertia = [max(float(v), i_min) for v in p["inertia"]]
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


def _part_rows(m, instances, rows) -> list[dict]:
    O = mujoco.mjtObj
    out = []
    for i, pid in enumerate(instances):
        b = _id(m, O.mjOBJ_BODY, f"part{i}")
        j = int(m.body_jntadr[b])
        out.append({"i": i, "type": pid, "body": b, "qpos": int(m.jnt_qposadr[j]), "dof": int(m.jnt_dofadr[j]),
                    "ray_geom": _id(m, O.mjOBJ_GEOM, f"part{i}_ray"),
                    "hull_geoms": [_id(m, O.mjOBJ_GEOM, f"part{i}_hull{k}") for k in range(rows[pid]["hulls"])],
                    "radius": rows[pid]["radius"]})
    return out


def _meta(m, st, crate, instances, rows, cfg, lib, seed, placed, flat, push) -> dict:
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
    robot_bodies = [b for b in range(1, m.nbody) if not m.body(b).name.startswith(("part", "crate", "goal"))]
    cp = st["crate_pose"]
    yaw = math.radians(cp["yaw_deg"])
    nsub = int(round(1.0 / cfg["control"]["hz"] / cfg["physics"]["timestep"]))
    F = cfg["fill"]
    spawns = []
    for p in placed:
        q = np.zeros(4)
        mujoco.mju_mat2Quat(q, flat[p["i"]][0].reshape(-1))
        spawns.append({"part": int(p["i"]), "pos": [float(v) for v in p["pos"]], "quat": [float(v) for v in q]})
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
        "crate": {**{k: crate[k] for k in ("id", "label", "outer_half", "inner_half", "visual", "scale")}, "kind": "bin",
                  "floor_z": 0.0, "rim_z": crate["rim_z"] - crate["floor_z"],
                  "pos": [cp["x"], cp["y"], 0.0 - crate["floor_z"]], "yaw": yaw, "quat": _yaw_quat(yaw)},
        "parts": _part_rows(m, instances, rows),
        "part_types": {pid: _part_type(rows[pid]) for pid in dict.fromkeys(instances)},
        "fill": {"mode": "place", "spawns": spawns, "settle_max_ticks": F["settle_max_ticks"],
                 "rest_speed": F["rest_speed"], "rest_ticks": F["rest_ticks"]},
        "push": {k: push[k] for k in ("target", "type", "ref", "axis", "up", "sym", "radius")}
                | {"goal": {k: push["goal"][k] for k in ("x", "y", "yaw", "cos", "sin", "pos", "quat")}},
        "config": {k: copy.deepcopy(cfg[k]) for k in ("physics", "control", "fill", "rules", "cell", "shape")},
    }


def _part_type(r: dict) -> dict:
    return {"label": r["label"], "source": r["source"], "class": r.get("class"), "material": r.get("material"),
            "surface": r.get("surface"), "visual": r["files"]["visual"], "visual_offset": r.get("visual_offset") or [0, 0, 0],
            "thumb": r.get("thumb"), "look": r.get("look"), "extents": r["extents_m"], "mass": r["mass"]}


def _flat(m, p, rng) -> tuple[np.ndarray, float, np.ndarray, float, list]:
    """A part lying flat: its smallest extent vertical, face up or down by `rng`, turned by a random yaw. Returns the
    rotation (body to world), the height of its origin over the floor, the centre of its footprint box (xy, relative to
    the origin), the footprint's bounding radius and its hull pieces' vertices in that rotation."""
    V = []
    for g in p["hull_geoms"]:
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
    A = np.concatenate(V)
    k = int(np.argmin(A.max(0) - A.min(0)))
    up = 1.0 if rng.random() < 0.5 else -1.0
    e = np.eye(3)
    zb = up * e[k]
    xb = e[(k + 1) % 3]
    Q = np.stack([xb, np.cross(zb, xb), zb])
    psi = float(rng.uniform(0.0, 2 * math.pi))
    Rz = np.array([[math.cos(psi), -math.sin(psi), 0.0], [math.sin(psi), math.cos(psi), 0.0], [0.0, 0.0, 1.0]])
    Rw = Rz @ Q
    W = A @ Rw.T
    lo, hi = W[:, :2].min(0), W[:, :2].max(0)
    c = (lo + hi) / 2
    r = float(np.linalg.norm(W[:, :2] - c, axis=1).max())
    return Rw, float(-W[:, 2].min()), c, r, [v @ Rw.T for v in V], {"axis": xb, "up": zb, "yaw": psi, "verts": A}


def _place(m, st, crate, part_rows, cfg, seed) -> tuple[list, list]:
    """One layer on the crate floor: the parts flat (`_flat`), largest first, each at a random spot where its footprint's
    bounding circle keeps `spacing` from every other one and `margin` from the walls; the whole layout starts over
    (`restarts`) when a part finds no spot in `tries_per_part`."""
    F = cfg["fill"]
    rng = np.random.default_rng([int(seed), 0x91ACE])
    flat = [_flat(m, p, rng) for p in part_rows]
    n = len(part_rows)
    (ix, iy), sp, mg, gap = crate["inner_half"], float(F["spacing"]), float(F["margin"]), float(F["lift_gap"])
    area = sum(math.pi * (f[3] + sp / 2) ** 2 for f in flat)
    if area > float(F["floor_fill_max"]) * 4 * ix * iy:
        raise SceneError(f"the parts cover {area / (4 * ix * iy):.0%} of the crate floor (at most {float(F['floor_fill_max']):.0%})")
    by_size = sorted(range(n), key=lambda i: (-flat[i][3], i))
    cp = st["crate_pose"]
    yaw = math.radians(cp["yaw_deg"])
    c, s = math.cos(yaw), math.sin(yaw)
    for attempt in range(int(F["restarts"])):
        placed = []
        for i in by_size:
            prng = np.random.default_rng([int(seed), 0x91ACE, attempt + 1, i])
            r = flat[i][3]
            mx, my = ix - r - mg, iy - r - mg
            if mx < 0 or my < 0:
                raise SceneError(f"part {part_rows[i]['type']} does not fit in the crate")
            spot = None
            for _ in range(int(F["tries_per_part"])):
                lx, ly = float(prng.uniform(-mx, mx)), float(prng.uniform(-my, my))
                if all(math.hypot(lx - q["x"], ly - q["y"]) >= r + q["r"] + sp for q in placed):
                    spot = lx, ly
                    break
            if spot is None:
                break
            lx, ly = spot
            off = flat[i][2]
            pos = [cp["x"] + c * lx - s * ly - off[0], cp["y"] + s * lx + c * ly - off[1], flat[i][1] + gap]
            placed.append({"i": i, "x": lx, "y": ly, "r": r, "pos": pos})
        else:
            return sorted(placed, key=lambda p: p["i"]), flat
    raise SceneError(f"{n} parts of these sizes do not fit side by side in this crate")


class _Shape:
    """The top and bottom surfaces of a union of convex pieces over a grid of xy points."""

    def __init__(self, pieces: list, h: float):
        from scipy.spatial import ConvexHull
        self.planes = []
        for P in pieces:
            try:
                self.planes.append(ConvexHull(P).equations)
            except Exception:
                self.planes.append(ConvexHull(P, qhull_options="QJ").equations)
        A = np.concatenate(pieces)
        lo, hi = A[:, :2].min(0), A[:, :2].max(0)
        X, Y = np.meshgrid(np.arange(lo[0], hi[0] + h, h), np.arange(lo[1], hi[1] + h, h))
        G = np.stack([X.ravel(), Y.ravel()], 1)
        t, b = self.surfaces(G)
        ok = np.isfinite(t)
        self.grid, self.top, self.bot = G[ok], t[ok], b[ok]

    def surfaces(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        top, bot = np.full(len(X), -np.inf), np.full(len(X), np.inf)
        for E in self.planes:
            s, nz = X @ E[:, :2].T + E[:, 3], E[:, 2]
            up, dn = nz > 1e-9, nz < -1e-9
            zt = (-s[:, up] / nz[up]).min(1)
            zb = (-s[:, dn] / nz[dn]).max(1)
            ok = zb <= zt + 1e-7
            side = ~(up | dn)
            if side.any():
                ok &= (s[:, side] <= 1e-7).all(1)
            top = np.where(ok, np.maximum(top, zt), top)
            bot = np.where(ok, np.minimum(bot, zb), bot)
        return top, bot


def shape_of(pieces: list, S: dict) -> dict:
    """What decides whether a part lying flat (its hull pieces in that pose, `_flat`) can be the target:
    `support`, the share of its footprint (convex hull, from above) covered by the convex hull of the points within
    `support_dz` of its lowest point (a part that would roll or rock has a thin one); `round`, its shape matches itself
    turned by 45 and by 30 degrees about the vertical axis through its footprint box centre (its yaw cannot be told);
    `sym`, the largest order 4, 6 or 2 under which it matches itself turned (1: none). Two shapes match when their top and
    bottom surfaces agree within `sym_dz` on all but `sym_share` of the grid points."""
    from scipy.spatial import ConvexHull
    A = np.concatenate(pieces)
    zmin = float(A[:, 2].min())
    low = A[A[:, 2] <= zmin + float(S["support_dz"])][:, :2]

    def area(P):
        try:
            return float(ConvexHull(P).volume) if len(P) >= 3 else 0.0
        except Exception:
            return 0.0
    foot = area(A[:, :2])
    support = area(low) / foot if foot > 0 else 0.0
    sh = _Shape(pieces, float(S["grid"]))
    c = (A[:, :2].min(0) + A[:, :2].max(0)) / 2
    tol, share = float(S["sym_dz"]), float(S["sym_share"])

    def match(theta: float) -> bool:
        if not len(sh.grid):
            return False
        R = np.array([[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]])
        t, b = sh.surfaces((sh.grid - c) @ R.T + c)
        ok = np.isfinite(t) & (np.abs(t - sh.top) <= tol) & (np.abs(b - sh.bot) <= tol)
        return 1.0 - float(ok.mean()) <= share
    rnd = match(math.pi / 4) and match(math.pi / 6)
    m2, m4, m6 = match(math.pi), match(math.pi / 2), match(math.pi / 3)
    sym = 4 if m4 else 6 if m6 and m2 else 2 if m2 else 1
    return {"support": round(support, 4), "round": bool(rnd or (m4 and m6)), "sym": sym, "foot_m2": foot}


def footprint(verts: np.ndarray, R: np.ndarray, pos) -> np.ndarray:
    """The convex footprint (xy, world, counter-clockwise) of a part's hull vertices `verts` (body frame) at rotation R
    and position pos."""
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


def _push(m, st, crate, part_rows, instances, rows, placed, flat, cfg, seed) -> dict:
    """The target and its goal. Candidates: parts whose sides fit `push.target` (largest side within size_mm, second
    side at least mid_mm, smallest side, the height it lies at, within thick_mm), whose flat pose stands on a face
    (support share at least `support`), that are not round, and whose footprint keeps `wall_clear` from the walls; the
    target is drawn among them (among those of `target_kind` when there are any); its start must be within `reach`. The goal (the footprint centre's
    x, y and the yaw) is drawn inside the crate (footprint `margin` from the walls), its footprint (convex, from above)
    `clear` of every other part's, at least `min_dist` from the start, turned at least min(min_yaw, 0.8 pi / sym) from it (modulo the
    symmetry), the start and the goal within `reach` (m, horizontal) of the robot base axis."""
    T, Gc = st["push"]["target"], st["push"]["goal"]
    (ix, iy) = crate["inner_half"]
    cp = st["crate_pose"]
    cyaw = math.radians(cp["yaw_deg"])
    c, s = math.cos(cyaw), math.sin(cyaw)
    shapes: dict[str, dict] = {}
    cand = []
    for p in placed:
        i = p["i"]
        aid = instances[i]
        e = sorted(float(v) * 1000 for v in rows[aid]["extents_m"])
        if not (T["size_mm"][0] <= e[2] <= T["size_mm"][1] and e[1] >= T["mid_mm"] and T["thick_mm"][0] <= e[0] <= T["thick_mm"][1]):
            continue
        if abs(p["x"]) + p["r"] > ix - T["wall_clear"] or abs(p["y"]) + p["r"] > iy - T["wall_clear"]:
            continue
        sx, sy = cp["x"] + c * p["x"] - s * p["y"], cp["y"] + s * p["x"] + c * p["y"]
        if not Gc["reach"][0] <= math.hypot(sx, sy) <= Gc["reach"][1]:
            continue
        key = f"{aid}:{'up' if flat[i][5]['up'].sum() > 0 else 'down'}"
        if key not in shapes:
            shapes[key] = shape_of(flat[i][4], cfg["shape"])
        sh = shapes[key]
        if sh["support"] < T["support"] or sh["round"]:
            continue
        cand.append((i, sh))
    if not cand:
        raise SceneError("no part can be the target (flat, pushable, not round, clear of the walls)")
    kind = [c for c in cand if instances[c[0]] == st.get("target_kind")]
    among = kind or cand
    rng = np.random.default_rng([int(seed), 0x9057])
    ti, sh = among[int(rng.integers(len(among)))]
    fT = flat[ti]
    Rw = fT[0]
    sym = int(sh["sym"])
    pT = next(p for p in placed if p["i"] == ti)
    rT = pT["r"]
    W = np.concatenate(fT[4])
    c3 = (W.min(0) + W.max(0)) / 2
    ref = Rw.T @ c3
    min_yaw = min(Gc["min_yaw"], 0.8 * math.pi / sym)
    yaw0 = fT[5]["yaw"]
    sx, sy = cp["x"] + c * pT["x"] - s * pT["y"], cp["y"] + s * pT["x"] + c * pT["y"]
    r_lo, r_hi = Gc["reach"]
    mx, my = ix - rT - Gc["margin"], iy - rT - Gc["margin"]
    if mx < 0 or my < 0:
        raise SceneError("the target does not fit in the crate with the goal margin")
    others = [(q, footprint(flat[q["i"]][5]["verts"], flat[q["i"]][0], q["pos"])) for q in placed if q["i"] != ti]
    vT = fT[5]["verts"]
    grng = np.random.default_rng([int(seed), 0x60A1])
    for _ in range(int(Gc["tries"])):
        lx, ly = float(grng.uniform(-mx, mx)), float(grng.uniform(-my, my))
        dyaw = float(grng.uniform(min_yaw, math.pi / sym)) * (1.0 if grng.random() < 0.5 else -1.0)
        if math.hypot(lx - pT["x"], ly - pT["y"]) < Gc["min_dist"]:
            continue
        gx, gy = cp["x"] + c * lx - s * ly, cp["y"] + s * lx + c * ly
        if not r_lo <= math.hypot(gx, gy) <= r_hi:
            continue
        Rz = np.array([[math.cos(dyaw), -math.sin(dyaw), 0.0], [math.sin(dyaw), math.cos(dyaw), 0.0], [0.0, 0.0, 1.0]])
        Rg = Rz @ Rw
        gpos = [gx - float((Rg @ ref)[0]), gy - float((Rg @ ref)[1]), pT["pos"][2]]
        fg = None
        for q, fq in others:
            if math.hypot(lx - q["x"], ly - q["y"]) >= rT + q["r"] + Gc["clear"]:
                continue
            fg = footprint(vT, Rg, gpos) if fg is None else fg
            if gap(fg, fq) < Gc["clear"]:
                break
        else:
            break
    else:
        raise SceneError("no goal for the target meets the goal constraints")
    gyaw = _wrap(yaw0 + dyaw)
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, Rg.reshape(-1))
    return {"target": int(ti), "type": instances[ti], "ref": [float(v) for v in ref], "axis": [float(v) for v in fT[5]["axis"]],
            "up": [float(v) for v in fT[5]["up"]], "sym": sym, "radius": float(rT), "support": sh["support"],
            "start": {"x": sx, "y": sy, "yaw": _wrap(yaw0)}, "dyaw": dyaw,
            "goal": {"x": gx, "y": gy, "yaw": gyaw, "cos": math.cos(gyaw), "sin": math.sin(gyaw),
                     "pos": gpos, "quat": [float(v) for v in q]}}


def _layout(placed, flat, part_rows) -> list[dict]:
    """Per part: its footprint centre in the body frame (`ref`), the footprint's bounding radius (`r`) and its hull
    vertices in the body frame (`verts`)."""
    out = []
    for p in placed:
        f = flat[p["i"]]
        W = np.concatenate(f[4])
        out.append({"i": p["i"], "ref": [float(v) for v in f[0].T @ ((W.min(0) + W.max(0)) / 2)], "r": float(f[3]),
                    "verts": f[5]["verts"]})
    return out
