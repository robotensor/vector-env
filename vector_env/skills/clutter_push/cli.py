"""The clutter-push commands of `vector-env --skill clutter-push`: scene, verify, pin."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from vector_env import __version__


def _parser(prog: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=prog, description="Clutter push: scenes and the replay verifier.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scene", help="print the scene of a seed as JSON")
    s.add_argument("--seed", type=int, required=True)
    s.add_argument("--index", type=int, default=None,
                   help="the index-th scene of the seed (seed_for, then the next sub-seeds as the round does)")
    s.add_argument("--draw", default=None, help="draw overrides as JSON (env.yaml draw)")
    s.add_argument("--summary", action="store_true", help="print a one-line summary instead of the scene")
    s.add_argument("--bundle", default=None, help="the asset bundle folder")
    v = sub.add_parser("verify", help="replay a log of rows on a scene and print the verifier's result")
    v.add_argument("--scene", required=True, help="scene JSON file")
    v.add_argument("--rows", required=True, help="file with the rows: base64 of float64, or a JSON list of rows")
    v.add_argument("--time-limit", type=float, default=None)
    v.add_argument("--hold", action="store_true", help="hold the last row until the verdict")
    v.add_argument("--claim", default=None, help="what the log claims, as JSON")
    v.add_argument("--bundle", default=None)
    p = sub.add_parser("pin", help="print the simulator's pin {skill, sim, code, mujoco, wasm}")
    p.add_argument("--bundle", default=None)
    return ap


def _summary(sc: dict) -> dict:
    return {"scene_id": sc["scene_id"], "seed": sc["seed"], "state_hash": sc["state_hash"], "target": sc["target"],
            "type": sc["meta"]["push"]["type"], "goal": sc["goal"], **sc["push"]}


def main(argv: list[str] | None = None, prog: str = "vector-env") -> int:
    a = _parser(prog).parse_args(argv)
    from . import assets, scenes, verifier
    from .compose import SceneError
    try:
        if a.cmd == "scene":
            draw = json.loads(a.draw) if a.draw else None
            if a.index is None:
                sc = scenes.generate(a.seed, draw, bundle=a.bundle)
            else:
                sc, err = scenes.draw_index(a.seed, a.index, draw, bundle=a.bundle)
                if sc is None:
                    raise SceneError(f"none of the {scenes.SEED_TRIES} draws places a valid scene: {err}")
            print(json.dumps(_summary(sc) if a.summary else sc, separators=(",", ":")))
            return 0
        if a.cmd == "verify":
            sc = json.loads(Path(a.scene).read_text())
            text = Path(a.rows).read_text().strip()
            rows = json.loads(text) if text.startswith("[") else text
            r = verifier.verify(sc, rows, time_limit_s=a.time_limit, hold=a.hold,
                                claim=json.loads(a.claim) if a.claim else None, bundle=a.bundle)
            print(json.dumps(r, separators=(",", ":")))
            return 0 if r.get("ok") else 1
        print(json.dumps(verifier.pin(a.bundle)))
        return 0
    except (SceneError, assets.AssetsError, verifier.VerifyError, OSError, ValueError) as e:
        print(f"{prog}: {e}", file=sys.stderr)
        return 2
