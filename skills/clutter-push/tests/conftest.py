import json
from pathlib import Path

import pytest

from vector_env.skills.clutter_push import assets

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATA = json.loads((HERE / "data" / "logs.json").read_text())
needs_bundle = pytest.mark.skipif(assets.find() is None, reason=assets.MISSING)


@pytest.fixture(scope="session")
def push_scenes():
    """The scenes the recorded logs were made on (seeds of data/logs.json), generated here."""
    from vector_env.skills.clutter_push import scenes
    if assets.find() is None:
        pytest.skip(assets.MISSING)
    return {int(s): scenes.generate(int(s)) for s in DATA["scenes"]}


def scene_of(push_scenes: dict, log: dict) -> dict:
    """The scene a log was recorded on, with the log's crafted goal when it has one."""
    sc = json.loads(json.dumps(push_scenes[log["seed"]]))
    if log.get("goal"):
        sc["meta"]["push"]["goal"].update(log["goal"])
    return sc
