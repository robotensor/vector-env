import base64
import json
import struct

import pytest

from conftest import DATA, needs_bundle, scene_of, task2
from vector_env.skills.clutter_push import rules, verifier

CASES = ("success", "lifted", "pinched", "dropped", "disturbed", "timed_out")


def test_the_outcomes():
    assert rules.OUTCOMES == CASES and rules.FAILURES == CASES[1:] and rules.PHYSICS_ERROR == "physics_error"


ROWS = [[0.5, -1.25, 3.0, -0.0, 1e-300, 2.5e10, 1.0], [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.0]]


def test_row_hashes_and_the_chain_are_the_console_formats():
    # vector-actions/1 and vector-console/1, the published vectors
    assert verifier.rows_hash(ROWS) == "8110603038cb9e9a"
    assert verifier.rows_hash([]) == "cbf29ce484222325"
    seed = verifier.chain_seed("n0nce", "s1", "scene-a")
    assert seed == "a84b0246363373a6"
    assert verifier.chain_next(seed, 0, 0, 2, "0123456789abcdef", ROWS) == "84e03fe56edce983"
    b64 = base64.b64encode(struct.pack("<14d", *[x for r in ROWS for x in r])).decode()
    assert verifier.rows_hash(b64) == "8110603038cb9e9a"


@needs_bundle
@pytest.mark.parametrize("name", CASES)
def test_each_recorded_log_verifies_to_its_rule(push_scenes, name):
    log = DATA["logs"][name]
    sc = scene_of(push_scenes, log)
    claim = {"marks": log["marks"], "outcome": name, "tick": log["tick"], "state_hash": log["state_hash"],
             "action_hash": verifier.rows_hash(log["rows"]), "in_range": True}
    r = verifier.verify(sc, log["rows"], time_limit_s=log.get("try_s"), claim=claim)
    assert r["ok"], r
    assert (r["outcome"], r["tick"], r["success"], r["checked"]) == (name, log["tick"], name == "success", len(log["marks"]))


@needs_bundle
@pytest.mark.parametrize("name", CASES)
def test_task_2_scenes_still_replay_to_their_recorded_verdicts(name):
    T = task2()
    log = T["logs"][name]
    sc = scene_of({int(k): v for k, v in T["scenes"].items()}, log)
    assert sc["env"]["task"] == 2
    claim = {"marks": log["marks"], "outcome": name, "tick": log["tick"], "state_hash": log["state_hash"],
             "action_hash": verifier.rows_hash(log["rows"])}
    r = verifier.verify(sc, log["rows"], time_limit_s=log.get("try_s"), claim=claim)
    assert r["ok"] and (r["outcome"], r["tick"]) == (name, log["tick"]), r


@needs_bundle
def test_a_changed_log_is_found(push_scenes):
    log = DATA["logs"]["success"]
    sc = scene_of(push_scenes, log)
    raw = bytearray(base64.b64decode(log["rows"]))
    k = 8 * 7 * 60
    raw[k:k + 8] = struct.pack("<d", struct.unpack("<d", raw[k:k + 8])[0] + 0.02)
    r = verifier.verify(sc, bytes(raw), hold=True, claim={"marks": log["marks"], "outcome": "success"})
    assert not r["ok"] and r["reason"] == "state_mismatch" and r["divergence"]["tick"] == 70
    real = json.loads(json.dumps(push_scenes[log["seed"]]))
    r = verifier.verify(real, log["rows"], hold=True, claim={"outcome": "success"})
    assert not r["ok"] and r["reason"] == "outcome_mismatch"
    r = verifier.verify({**sc, "state_hash": "0" * 16}, log["rows"])
    assert not r["ok"] and r["reason"] == "scene_error"


@needs_bundle
def test_probe_and_pin(push_scenes):
    sc = push_scenes[4]
    p = verifier.probe(sc)
    assert p["start"] == sc["state_hash"] and len(p["marks"]) == 8 and verifier.probe(sc) == p
    pin = verifier.pin()
    assert pin["skill"] == "clutter-push" and set(pin) == {"skill", "sim", "code", "mujoco", "wasm"}
    assert verifier.prepare(sc)
