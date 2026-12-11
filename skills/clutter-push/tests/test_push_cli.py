import json

from conftest import DATA, needs_bundle
from vector_env import command
from vector_env.skills.clutter_push import cli


@needs_bundle
def test_scene_and_verify_commands(tmp_path, capsys):
    assert command.main(["--skill", "clutter-push", "scene", "--seed", "4", "--summary"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["scene_id"] == DATA["scenes"]["4"]["scene_id"] and s["state_hash"] == DATA["scenes"]["4"]["state_hash"]
    assert set(s) >= {"target", "type", "goal", "start", "dist_m", "dyaw_rad", "sym", "parts"}
    log = DATA["logs"]["pinched"]
    assert cli.main(["scene", "--seed", str(log["seed"])]) == 0
    sc = json.loads(capsys.readouterr().out)
    (tmp_path / "scene.json").write_text(json.dumps(sc))
    (tmp_path / "rows.b64").write_text(log["rows"])
    assert cli.main(["verify", "--scene", str(tmp_path / "scene.json"), "--rows", str(tmp_path / "rows.b64"),
                     "--claim", json.dumps({"outcome": "pinched"})]) == 0
    r = json.loads(capsys.readouterr().out)
    assert (r["ok"], r["outcome"], r["tick"]) == (True, "pinched", log["tick"])
    assert cli.main(["verify", "--scene", str(tmp_path / "scene.json"), "--rows", str(tmp_path / "rows.b64"),
                     "--claim", json.dumps({"outcome": "success"})]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "outcome_mismatch"
    assert cli.main(["pin"]) == 0
    assert json.loads(capsys.readouterr().out)["skill"] == "clutter-push"


def test_errors_exit_2(capsys):
    assert cli.main(["scene", "--seed", "1", "--draw", "{not json"]) == 2
    assert capsys.readouterr().err.startswith("vector-env: ")
    assert cli.main(["verify", "--scene", "/nonexistent/scene.json", "--rows", "x"]) == 2
