import json
import math

import numpy as np
import pytest

from conftest import DATA, needs_bundle
from vector_env.skills.clutter_push import compose, rules, scenes
from vector_env.skills.clutter_push.compose import SceneError, footprint, gap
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


@needs_bundle
def test_drawn_scenes_meet_the_constraints():
    from vector_env.skills.clutter_push.settings import part_lists
    D = scenes.merged_draw()
    P0, G = D["place"], D["goal"]
    targets = part_lists()["targets"]
    for i in range(6):
        sc, err = scenes.draw_index(11, i)
        assert sc is not None, err
        m, P, push = sc["meta"], sc["meta"]["push"], sc["push"]
        n = len(m["parts"])
        assert n == scenes.count_for(scenes.seed_for(11, i)) and push["parts"] == n
        assert sc["target"] == P["target"] == 0 and P["type"] in targets
        assert P["sym"] == targets[P["type"]][m["settings"]["parts"][0]["face"]]
        assert len({p["type"] for p in m["parts"]}) == n
        assert m["table"]["x"] == [0.3, 1.2] and m["table"]["y"] == [-0.6, 0.6] and m["table"]["z"] == 0.0
        assert P["sym"] in (1, 2, 4, 6)
        g = P["goal"]
        assert math.isclose(g["cos"], math.cos(g["yaw"])) and math.isclose(g["sin"], math.sin(g["yaw"]))
        assert P0["area"]["x"][0] <= g["x"] <= P0["area"]["x"][1] and P0["area"]["y"][0] <= g["y"] <= P0["area"]["y"][1]
        assert P0["reach"][0] <= math.hypot(g["x"], g["y"]) <= P0["reach"][1]
        st = push["start"]
        assert P0["region"]["x"][0] - 0.02 <= st["x"] <= P0["region"]["x"][1] + 0.02
        assert P0["region"]["y"][0] - 0.02 <= st["y"] <= P0["region"]["y"][1] + 0.02
        assert push["dist_m"] >= G["min_dist"] - 0.01
        # the goal footprint is clear of every other part's at the start
        fg = footprint(_verts(sc, P["target"]), _mat(g["quat"]), g["pos"])
        for s in m["fill"]["spawns"]:
            if s["part"] != P["target"]:
                assert gap(fg, footprint(_verts(sc, s["part"]), _mat(s["quat"]), s["pos"])) >= G["clear"] - 1e-9
        assert m["config"]["rules"] == rules.defaults()
        assert m["config"]["rules"]["try_s"] == 60.0
        assert "goal_marker" in sc["xml"] and 'contype="0"' in sc["xml"].split('name="goal_marker"')[1].split("/>")[0]
        assert sc["env"]["task"] == scenes.task_version() == 2


def _verts(sc, i):
    """A part's collision hull vertices in its body frame, read from the scene's own model."""
    import mujoco
    from vector_env.skills.clutter_push import assets
    spec = mujoco.MjSpec.from_string(sc["xml"])
    spec.meshdir = str(assets.resolve()) + "/"
    m = spec.compile()
    return np.concatenate(compose.hull_pieces(m, sc["meta"]["parts"][i]["hull_geoms"]))


def test_the_counts_take_turns_over_the_seeds():
    n = [scenes.count_for(s) for s in range(300)]
    assert n[:6] == [4, 8, 12, 4, 8, 12] and {k: n.count(k) for k in (4, 8, 12)} == {4: 100, 8: 100, 12: 100}
    assert scenes.count_for(5, {"count": 7}) == 7
    for bad in (0, -1, 2.5, True):
        with pytest.raises(SceneError):
            scenes.count_for(1, {"count": bad})


def test_the_draw_settings():
    from vector_env.skills.clutter_push.settings import part_lists
    L = part_lists()
    targets = L["targets"]
    clutter = {i: f for ids in L["clutter"].values() for i, f in ids.items()}
    for seed in range(40):
        st = scenes.settings_for(seed)
        assert st == scenes.settings_for(seed)
        ids = [p["id"] for p in st["parts"]]
        assert len(ids) == scenes.count_for(seed) and len(set(ids)) == len(ids)
        assert st["parts"][0]["face"] in targets[ids[0]]
        assert all(p["face"] in clutter[p["id"]] for p in st["parts"][1:])
        assert "rules" not in st and "control" not in st
    classes = {c for seed in range(40) for p in scenes.settings_for(seed)["parts"][1:]
               for c, ids in L["clutter"].items() if p["id"] in ids}
    assert classes == set(L["clutter"])
    st = scenes.settings_for(1, {"rules": {"disturb_m": 0.05}, "control": {"max_joint_speed": 2.0}, "goal": {"min_dist": 0.2}})
    assert st["rules"] == {"disturb_m": 0.05} and st["push"]["goal"]["min_dist"] == 0.2
    assert st["push"]["goal"]["clear"] == scenes.default_draw()["goal"]["clear"]


@needs_bundle
def test_rules_and_control_go_into_meta_config():
    from vector_env.skills.clutter_push.settings import part_lists
    st = scenes.settings_for(4, {"rules": {"disturb_m": 0.05, "try_s": 30}, "control": {"max_joint_speed": 2.0}})
    c = compose.compose(st, 4)
    R = c["meta"]["config"]["rules"]
    assert R["disturb_m"] == 0.05 and R["try_s"] == 30.0 and R["pos_tol"] == rules.defaults()["pos_tol"]
    assert c["meta"]["config"]["control"]["max_joint_speed"] == 2.0
    for bad in ({"nope": 1}, {"pos_tol": -1}, {"pinch_cos": 2}, {"hold_s": "x"}):
        with pytest.raises(SceneError):
            compose.compose({**st, "rules": bad}, 4)
    with pytest.raises(SceneError):
        compose.compose({**st, "push": {"place": st["push"]["place"]}}, 4)
    with pytest.raises(SceneError):
        compose.compose({**st, "parts": [{"id": "nope", "face": "up"}] + st["parts"][1:]}, 4)
    with pytest.raises(SceneError):
        compose.compose({**st, "parts": [{"id": st["parts"][0]["id"], "face": "side"}]}, 4)
    L = part_lists()
    not_target = next(i for ids in L["clutter"].values() for i in ids if i not in L["targets"])
    with pytest.raises(SceneError, match="is not on the target list"):
        compose.compose({**st, "parts": [{"id": not_target, "face": "up"}]}, 4)
    with pytest.raises(SceneError):
        compose.compose({**st, "parts": st["parts"] * 3}, 4)


def _box(x, y, z):
    return np.array([[sx * x, sy * y, sz * z] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)], float)


def test_footprint_gap():
    A = footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0, 0, 0])
    B = footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0.05, 0, 0])
    assert math.isclose(gap(A, B), 0.03)
    assert gap(A, footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0.015, 0, 0])) < 0
