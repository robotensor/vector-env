import json
import math

import numpy as np
import pytest

from conftest import DATA, needs_bundle
from vector_env.skills.clutter_push import compose, rules, scenes
from vector_env.skills.clutter_push.compose import SceneError, footprint, gap, shape_of
from vector_env.skills.clutter_push.scenes import _mat


@needs_bundle
def test_the_same_seed_gives_the_same_scene(push_scenes):
    for seed, want in DATA["scenes"].items():
        sc = push_scenes[int(seed)]
        assert {k: sc[k] for k in want} == want, seed
    a, b = scenes.generate(4), scenes.generate(4)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert scenes.scene_digest(a) == scenes.scene_digest(b)
    assert scenes.scene_digest(a) != scenes.scene_digest(push_scenes[6])
    assert set(scenes.KEYS) <= set(a) and a["scene_id"] == f"p4-{a['state_hash'][:8]}"
    assert scenes.verify(a)
    assert not scenes.verify({**a, "state_hash": "0" * 16})


def _crate_local(sc, x, y):
    c = sc["meta"]["crate"]
    dx, dy = x - c["pos"][0], y - c["pos"][1]
    cs, sn = math.cos(c["yaw"]), math.sin(c["yaw"])
    return cs * dx + sn * dy, -sn * dx + cs * dy


@needs_bundle
def test_drawn_scenes_meet_the_constraints():
    D = scenes.merged_draw()
    T, G = D["target"], D["goal"]
    for i in range(8):
        sc, err = scenes.draw_index(11, i)
        assert sc is not None, err
        m, P, push = sc["meta"], sc["meta"]["push"], sc["push"]
        n = len(m["parts"])
        assert D["count"][0] <= n <= D["count"][1] and push["parts"] == n
        assert sc["target"] == P["target"] and m["crate"]["id"] == D["crate"]
        ext = sorted(v * 1000 for v in m["part_types"][P["type"]]["extents"])
        assert T["size_mm"][0] <= ext[2] <= T["size_mm"][1] and ext[1] >= T["mid_mm"]
        assert T["thick_mm"][0] <= ext[0] <= T["thick_mm"][1]
        assert P["sym"] in (1, 2, 4, 6)
        g = P["goal"]
        assert math.isclose(g["cos"], math.cos(g["yaw"])) and math.isclose(g["sin"], math.sin(g["yaw"]))
        lx, ly = _crate_local(sc, g["x"], g["y"])
        ix, iy = m["crate"]["inner_half"]
        assert abs(lx) <= ix - P["radius"] - G["margin"] + 1e-9 and abs(ly) <= iy - P["radius"] - G["margin"] + 1e-9
        assert G["reach"][0] <= math.hypot(g["x"], g["y"]) <= G["reach"][1]
        assert G["reach"][0] - 0.01 <= math.hypot(push["start"]["x"], push["start"]["y"]) <= G["reach"][1] + 0.01
        assert push["dist_m"] >= G["min_dist"]
        assert push["dyaw_rad"] >= min(G["min_yaw"], 0.8 * math.pi / P["sym"]) - 1e-6
        # the goal footprint is clear of every other part's at the start
        fg = footprint(_verts(sc, P["target"]), _mat(g["quat"]), g["pos"])
        for j, s in enumerate(m["fill"]["spawns"]):
            if s["part"] != P["target"]:
                assert gap(fg, footprint(_verts(sc, s["part"]), _mat(s["quat"]), s["pos"])) >= G["clear"] - 1e-9
        assert m["config"]["rules"] == rules.defaults()
        assert m["config"]["rules"]["try_s"] == 120.0
        assert "goal_marker" in sc["xml"] and 'contype="0"' in sc["xml"].split('name="goal_marker"')[1].split("/>")[0]


def _verts(sc, i):
    """A part's hull vertices in its body frame, read from the scene's own model."""
    import mujoco
    from vector_env.skills.clutter_push import assets
    spec = mujoco.MjSpec.from_string(sc["xml"])
    spec.meshdir = str(assets.resolve()) + "/"
    m = spec.compile()
    p = sc["meta"]["parts"][i]
    V = []
    for g in p["hull_geoms"]:
        mid = int(m.geom_dataid[g])
        a, k = int(m.mesh_vertadr[mid]), int(m.mesh_vertnum[mid])
        R = np.zeros(9)
        mujoco.mju_quat2Mat(R, m.geom_quat[g])
        V.append(m.mesh_vert[a:a + k].astype(float) @ R.reshape(3, 3).T + m.geom_pos[g])
    return np.concatenate(V)


@needs_bundle
def test_the_draw_settings():
    for seed in range(40):
        st = scenes.settings_for(seed)
        assert st == scenes.settings_for(seed)
        n = sum(st["parts"].values())
        assert 6 <= n <= 15 and 1 <= len(st["parts"]) <= 6
        assert st["target_kind"] in st["parts"] and st["crate"] == "xs"
        assert "rules" not in st and "control" not in st
    st = scenes.settings_for(1, {"rules": {"disturb_m": 0.05}, "control": {"max_joint_speed": 2.0}, "goal": {"min_dist": 0.2}})
    assert st["rules"] == {"disturb_m": 0.05} and st["push"]["goal"]["min_dist"] == 0.2
    assert st["push"]["goal"]["clear"] == scenes.default_draw()["goal"]["clear"]


@needs_bundle
def test_rules_and_control_go_into_meta_config():
    st = scenes.settings_for(4, {"rules": {"disturb_m": 0.05, "try_s": 30}, "control": {"max_joint_speed": 2.0}})
    st.pop("min_parts")
    c = compose.compose(st, 4)
    R = c["meta"]["config"]["rules"]
    assert R["disturb_m"] == 0.05 and R["try_s"] == 30.0 and R["pos_tol"] == rules.defaults()["pos_tol"]
    assert c["meta"]["config"]["control"]["max_joint_speed"] == 2.0
    for bad in ({"nope": 1}, {"pos_tol": -1}, {"pinch_cos": 2}, {"hold_s": "x"}):
        with pytest.raises(SceneError):
            compose.compose({**st, "rules": bad}, 4)
    with pytest.raises(SceneError):
        compose.compose({**st, "push": {"target": st["push"]["target"]}}, 4)
    with pytest.raises(SceneError):
        compose.compose({**st, "crate": "nope"}, 4)


def _box(x, y, z):
    return np.array([[sx * x, sy * y, sz * z] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)], float)


def _cyl(r, h, n=32, axis=2):
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    P = np.concatenate([np.stack([r * np.cos(a), r * np.sin(a), np.full(n, z)], 1) for z in (-h / 2, h / 2)])
    return P[:, [1, 2, 0]] if axis == 0 else P


def test_shape_of():
    S = compose.config()["shape"]
    rect = shape_of([_box(0.04, 0.02, 0.01)], S)
    assert rect["sym"] == 2 and not rect["round"] and rect["support"] > 0.95
    assert shape_of([_box(0.03, 0.03, 0.01)], S)["sym"] == 4
    disc = shape_of([_cyl(0.03, 0.01)], S)
    assert disc["round"]
    rod = shape_of([_cyl(0.01, 0.08, axis=0)], S)
    assert rod["support"] < 0.3
    L = shape_of([_box(0.04, 0.01, 0.01) + [0.0, -0.03, 0], _box(0.01, 0.04, 0.01) + [-0.03, 0.0, 0]], S)
    assert L["sym"] == 1 and not L["round"]


def test_footprint_gap():
    A = footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0, 0, 0])
    B = footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0.05, 0, 0])
    assert math.isclose(gap(A, B), 0.03)
    assert gap(A, footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0.015, 0, 0])) < 0
