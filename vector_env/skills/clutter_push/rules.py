"""The outcomes of a clutter-push try and the rule settings a scene is made with (the rules run in the simulator)."""
from __future__ import annotations

import copy

from .settings import cell_config

OUTCOMES = ("success", "lifted", "pinched", "dropped", "disturbed", "timed_out")
FAILURES = OUTCOMES[1:]
PHYSICS_ERROR = "physics_error"


def defaults() -> dict:
    """config.yaml `rules` with `try_s` (env.yaml task.time_limit_s): what meta.config.rules holds unless the draw's
    `rules` set other values."""
    return copy.deepcopy(cell_config()["rules"])
