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
        k = scenes.tier_for(scenes.seed_for(11, i))
        assert n <= scenes.count_for(scenes.seed_for(11, i)) and push["parts"] == n and n >= 8
        assert m["settings"]["push"]["place"]["gap"] == D["tiers"][k]["gap"]
        assert sc["target"] == P["target"] == 0 and P["type"] in targets
        assert P["sym"] == targets[P["type"]][m["settings"]["parts"][0]["face"]] and P["sym"] in (1, 2)
        assert len({p["type"] for p in m["parts"]}) == n and P["pile"] == push["pile"] == 0
        assert m["table"]["x"] == [0.3, 1.2] and m["table"]["y"] == [-0.6, 0.6] and m["table"]["z"] == 0.0
        g = P["goal"]
        assert math.isclose(g["cos"], math.cos(g["yaw"])) and math.isclose(g["sin"], math.sin(g["yaw"]))
        R0 = P0["region"]
        assert R0["x"][0] <= g["x"] <= R0["x"][1] and R0["y"][0] <= g["y"] <= R0["y"][1]
        st = push["start"]
        assert R0["x"][0] - 0.02 <= st["x"] <= R0["x"][1] + 0.02 and R0["y"][0] - 0.02 <= st["y"] <= R0["y"][1] + 0.02
        assert push["dist_m"] >= G["min_dist"] - 0.01 and push["dyaw_rad"] >= G["turn"] and push["near"] >= 1
        # every part's footprint centre in the patch, the goal footprint clear of every other part's, the parts
        # `gap` apart, and the layout fails no check
        fg = footprint(_verts(sc, P["target"]), _mat(g["quat"]), g["pos"])
        polys = []
        for s in m["fill"]["spawns"]:
            f = footprint(_verts(sc, s["part"]), _mat(s["quat"]), s["pos"])
            c = (f.min(0) + f.max(0)) / 2
            assert P0["patch"]["x"][0] - 1e-9 <= c[0] <= P0["patch"]["x"][1] + 1e-9
            assert P0["patch"]["y"][0] - 1e-9 <= c[1] <= P0["patch"]["y"][1] + 1e-9
            assert P0["reach"][0] <= math.hypot(*c) <= P0["reach"][1]
            if s["part"] != P["target"]:
                assert gap(fg, f) >= G["clear"] - 1e-9
                polys.append(f)
        for a_ in range(len(polys)):
            for b_ in range(a_):
                assert gap(polys[a_], polys[b_]) >= D["tiers"][k]["gap"] - 1e-9
        assert m["config"]["rules"] == {**rules.defaults(), **DENSE}
        assert m["config"]["rules"]["try_s"] == 60.0
        assert "goal_marker" in sc["xml"] and 'contype="0"' in sc["xml"].split('name="goal_marker"')[1].split("/>")[0]
        assert sc["env"]["task"] == scenes.task_version() == 3


def _verts(sc, i):
    """A part's collision hull vertices in its body frame, read from the scene's own model."""
    import mujoco
    from vector_env.skills.clutter_push import assets
    spec = mujoco.MjSpec.from_string(sc["xml"])
    spec.meshdir = str(assets.resolve()) + "/"
    m = spec.compile()
    return np.concatenate(compose.hull_pieces(m, sc["meta"]["parts"][i]["hull_geoms"]))


def test_the_tiers_take_turns_over_the_seeds():
    D = scenes.merged_draw()
    k = [scenes.tier_for(s) for s in range(300)]
    assert len(D["tiers"]) == 3 and k[:6] == [0, 1, 2, 0, 1, 2] and {t: k.count(t) for t in (0, 1, 2)} == {0: 100, 1: 100, 2: 100}
    assert [t["gap"] for t in D["tiers"]] == sorted((t["gap"] for t in D["tiers"]), reverse=True)
    assert scenes.tier_for(5, {"tier": 0}) == 0 and scenes.count_for(5, {"tier": 2}) == D["tiers"][2]["parts"]
    assert scenes.count_for(7, {"tiers": [{"parts": 6, "gap": 0.03}]}) == 6
    for bad in (-1, 3, 1.5, True):
        with pytest.raises(SceneError):
            scenes.tier_for(1, {"tier": bad})
    for bad in ([], [{"parts": 1, "gap": 0.01}], [{"parts": 6}], [{"parts": 6, "gap": -1}]):
        with pytest.raises(SceneError):
            scenes.count_for(1, {"tiers": bad})


DENSE = {"disturb_m": 0.10, "disturb_count_m": 0.03, "disturb_count_max": 2, "tip_cos": 0.707}


@needs_bundle
def test_the_draw_settings():
    from vector_env.skills.clutter_push import assets, library
    from vector_env.skills.clutter_push.settings import part_lists
    L = part_lists()
    D = scenes.merged_draw()
    targets = L["targets"]
    clutter = {i: f for ids in L["clutter"].values() for i, f in ids.items()}
    b = assets.resolve()
    for seed in range(30):
        st = scenes.settings_for(seed)
        assert st == scenes.settings_for(seed)
        ids = [p["id"] for p in st["parts"]]
        assert len(ids) == scenes.count_for(seed) and len(set(ids)) == len(ids)
        assert math.pi / targets[ids[0]][st["parts"][0]["face"]] >= D["goal"]["turn"] + compose.TURN_DRAW
        assert all(p["face"] in clutter[p["id"]] for p in st["parts"][1:])
        for i in ids[1:]:
            e = sorted(library.get(b, i)["extents_m"])
            assert e[0] >= D["clutter"]["min_height"] - 1e-9 and e[1] >= D["clutter"]["min_width"] - 1e-9
        assert st["push"]["place"]["gap"] == D["tiers"][scenes.tier_for(seed)]["gap"]
        assert st["rules"] == DENSE and "control" not in st
    classes = {c for seed in range(30) for p in scenes.settings_for(seed)["parts"][1:]
               for c, ids in L["clutter"].items() if p["id"] in ids}
    assert classes == set(L["clutter"])
    st = scenes.settings_for(1, {"rules": {"disturb_m": 0.05}, "control": {"max_joint_speed": 2.0}, "goal": {"min_dist": 0.2},
                                 "pile": {"parts": 3}})
    assert st["rules"] == {"disturb_m": 0.05} and st["push"]["goal"]["min_dist"] == 0.2
    assert st["push"]["goal"]["clear"] == scenes.default_draw()["goal"]["clear"]
    assert st["push"]["pile"] == {"parts": 3, "tries": D["pile"]["tries"]} and len(st["parts"]) == scenes.count_for(1) + 3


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
    with pytest.raises(SceneError, match="push.pile.parts"):
        compose.compose({**st, "push": {**st["push"], "pile": {"parts": len(st["parts"]) - 1, "tries": 10}}}, 4)
    with pytest.raises(SceneError, match="push.goal.turn"):
        compose.compose({**st, "push": {**st["push"], "goal": {**st["push"]["goal"], "turn": 4.0}}}, 4)


def _box(x, y, z):
    return np.array([[sx * x, sy * y, sz * z] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)], float)


def test_footprint_gap():
    A = footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0, 0, 0])
    B = footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0.05, 0, 0])
    assert math.isclose(gap(A, B), 0.03)
    assert gap(A, footprint(_box(0.01, 0.01, 0.01), np.eye(3), [0.015, 0, 0])) < 0


def _square(cx, cy, h):
    return np.array([[cx - h, cy - h], [cx + h, cy - h], [cx + h, cy + h], [cx - h, cy + h]], float)


def test_the_no_clean_path_check():
    table = {"x": [0.3, 1.2], "y": [-0.6, 0.6]}
    start, goal = _square(0.5, 0.0, 0.03), _square(0.9, 0.0, 0.03)
    rho, c = compose.incircle(start, 0.002)
    assert 0.027 <= rho <= 0.03 and abs(c[0] - 0.5) < 0.003 and abs(c[1]) < 0.003
    # a wall across the table between them with one opening: blocked when the opening is narrower than the disc
    # plus the margin on both sides, open when it is wider
    def wall(opening):
        return [np.array([[0.69, -0.6], [0.71, -0.6], [0.71, -opening / 2], [0.69, -opening / 2]]),
                np.array([[0.69, opening / 2], [0.71, opening / 2], [0.71, 0.6], [0.69, 0.6]])]
    r = compose.no_clean_path(start, goal, wall(0.05), table, 0.002, 0.01)
    assert r["ok"] and r["reason"] is None and r["radius"] == round(rho, 6)
    r = compose.no_clean_path(start, goal, wall(0.12), table, 0.002, 0.01)
    assert not r["ok"] and r["reason"] == "a clean path joins the start and the goal"
    assert not compose.no_clean_path(start, goal, [], table, 0.002, 0.01)["ok"]
    near = [_square(0.5, 0.037, 0.005)]
    assert compose.no_clean_path(start, goal, wall(0.05) + near, table, 0.002, 0.01)["reason"].startswith("the target's start")
    assert compose.near_parts(goal, wall(0.05) + [_square(0.9, 0.055, 0.01)], 0.03) == 1
    assert compose.sym_turn(0.1, 0.1 + math.pi, 2) < 1e-9 and math.isclose(compose.sym_turn(0.0, 1.0, 1), 1.0)


@needs_bundle
def test_pile_mode_rests_parts_on_others():
    sc, err = scenes.draw_index(5, 0, {"pile": {"parts": 4}, "tier": 1})
    assert sc is not None, err
    m = sc["meta"]
    n_pile = m["push"]["pile"]
    assert 1 <= n_pile <= 4 and sc["push"]["pile"] == n_pile
    sp = m["fill"]["spawns"]
    # a piled part starts above a part at least clutter.min_height high
    assert all(s["pos"][2] >= scenes.merged_draw()["clutter"]["min_height"] for s in sp[len(sp) - n_pile:])
