from conftest import needs_bundle
from vector_env.skills.clutter_push import assets, pushtest
from vector_env.skills.clutter_push.compose import asset
from vector_env.skills.clutter_push.settings import cell_config, part_lists

FACES = {"up", "down"}


def test_the_part_lists_are_whole():
    L = part_lists()
    T = cell_config()["push_test"]
    assert L["format"] == pushtest.FORMAT and L["test"] == {k: T[k] for k in sorted(T)}
    assert L["passed"]["targets"] == len(L["targets"]) > 100
    assert L["passed"]["target_faces"] == sum(len(f) for f in L["targets"].values())
    assert L["passed"]["clutter"] == sum(len(ids) for ids in L["clutter"].values()) > 300
    assert L["tested"]["target_faces"] == 2 * L["tested"]["targets"]
    assert sum(L["failed_faces"].values()) + L["passed"]["target_faces"] == L["tested"]["target_faces"]
    for faces in L["targets"].values():
        assert faces and set(faces) <= FACES and all(s in (1, 2, 4, 6) for s in faces.values())
    for ids in L["clutter"].values():
        assert all(f and set(f) <= FACES for f in ids.values())
    assert list(L["targets"]) == sorted(L["targets"])


@needs_bundle
def test_the_part_lists_come_from_the_bundle_candidates():
    b = assets.resolve()
    L = part_lists()
    T = cell_config()["push_test"]
    tc, cc = pushtest.candidates(b, T["target"]), pushtest.candidates(b, T["clutter"])
    assert (len(tc), len(cc)) == (L["tested"]["targets"], L["tested"]["clutter"])
    assert set(L["targets"]) <= {a for a, _ in tc}
    assert L["assets_version"] == assets.pinned()["version"]
    for aid in list(L["targets"])[:20]:
        e = sorted(1000 * v for v in asset(aid, b)["extents_m"])
        S = T["target"]
        assert S["size_mm"][0] <= e[2] <= S["size_mm"][1] and e[0] >= S["thin_mm"] and e[1] >= S["mid_share"] * e[2]


@needs_bundle
def test_the_push_test_gives_the_listed_result_again():
    b = assets.resolve()
    L = part_lists()
    T = cell_config()["push_test"]
    tc = [a for a, _ in pushtest.candidates(b, T["target"])]
    passed = [a for a in tc if a in L["targets"]][:3]
    failed = [a for a in tc if a not in L["targets"]][:3]
    for aid in passed + failed:
        r = pushtest.test_target(b, aid)
        ok = {f: r["sym"][f] for f, why in r["faces"].items() if why is None}
        assert ok == L["targets"].get(aid, {}), aid
        for face, pushes in r["pushes"].items():
            assert len(pushes) in (0, len(pushtest.STRAIGHT) + len(pushtest.TURNS))


def test_a_push_is_judged_by_its_numbers():
    T = cell_config()["push_test"]
    good = {"ok": True, "tilt": 0.02, "tilt_end": 0.01, "rise": 0.001, "v": 0.0, "w": 0.0, "slide": 0.0,
            "moved": 0.1, "along": 0.99, "dyaw": 0.02}
    assert pushtest.judge(good, 0, T) is None
    assert pushtest.judge({**good, "tilt": 1.0}, 0, T) == "tips"
    assert pushtest.judge({**good, "rise": 0.03}, 0, T) == "rises"
    assert pushtest.judge({**good, "slide": 0.1}, 0, T) == "slides on"
    assert pushtest.judge({**good, "along": 0.2}, 0, T) == "goes astray"
    assert pushtest.judge({**good, "dyaw": 1.0}, 0, T) == "spins"
    assert pushtest.judge({**good, "dyaw": 0.3}, 1, T) is None
    assert pushtest.judge({**good, "dyaw": -0.3}, 1, T) == "does not turn"
    assert pushtest.judge({**good, "dyaw": 2.0}, 1, T) == "spins"
    assert pushtest.judge({**good, "ok": False}, 0, T) == "physics"
