# Clutter push

Push and turn one part to its goal pose among other parts in a crate, without grasping it. Skill id `clutter-push`.

The cell is bin-picking's: a UR10e arm with a 2-finger gripper over a crate on a table, driven by the same phone
controller and the same control rows (20 per second: 6 joint targets and the grip). The crate holds one layer of
6–15 parts lying flat; one of them is the target. A green copy of the target shows its goal: a position and a yaw on
the crate floor. The copy collides with nothing.

The spec is [spec.md](spec.md); the engine and its rules are vector-sim's `js/skills/clutter-push/`.

## The try

A try starts from the scene's settled state and ends at the first of:

| outcome | when |
|---|---|
| `success` | the target is within 50 mm and 0.1 rad of its goal (a symmetric part may face any of its matching ways), lying flat and at rest, for 0.5 s |
| `pinched` | both finger pads press the target from opposite sides in the same tick |
| `lifted` | the target rises more than 15 mm |
| `disturbed` | another part moves more than 30 mm, or any part leaves the crate |
| `timed_out` | 120 s passed, or the player gave up |
| `physics_error` | the simulation diverged |

These are the scene's settings now (`meta.config.rules` and env.yaml `task.time_limit_s`); each scene carries its
own. Hitting the crate is counted (`crate_hits`) but ends nothing.

## Scenes

```bash
.venv/bin/vector-env --skill clutter-push scene --seed 7 > scene.json         # the scene of seed 7
.venv/bin/vector-env --skill clutter-push scene --seed 7 --summary           # one line: id, target, goal, start
.venv/bin/vector-env --skill clutter-push scene --seed 7 --index 3           # the round's 4th scene of seed 7
.venv/bin/vector-env --skill clutter-push scene --seed 7 --draw '{"count": [6, 8]}'
```

The same seed always gives the same scene. A seed whose draw cannot meet the constraints is refused (exit 2);
`--index` tries the next sub-seeds, up to 8, as a round does. What a draw may set, with the values now:

| setting | now |
|---|---|
| parts, kinds | 6–15 parts of 2–6 kinds, one layer |
| the target | largest side 50–130 mm, middle side at least 35 mm, 10–60 mm thick; stands on a face, is not round, starts at least 30 mm from the walls |
| the goal | at least 0.1 m from the start and turned at least 0.5 rad (less for a symmetric part); 20 mm from the walls and 15 mm from every other part |
| reach | start and goal 0.45–1.05 m from the robot base |
| `control` | an optional joint speed cap, as bin-picking's |
| `rules` | any rule threshold above |

## Verify

```bash
.venv/bin/vector-env --skill clutter-push verify --scene scene.json --rows rows.b64 [--claim '{"outcome": "success", "tick": 812}']
.venv/bin/vector-env --skill clutter-push pin
```

`verify` replays the rows from the scene's start on the vector-sim engine and prints the verdict,
the tick, the final state hash, the action hash and the metrics; it exits 1 when the log or a claim does not hold.
`--rows` is base64 of float64 rows or a JSON list of rows. `pin` prints what makes two simulators agree.

```python
from vector_env.skills.clutter_push import scenes, verifier

sc = scenes.generate(7)
r = verifier.verify(sc, rows)          # {"ok", "outcome", "tick", "state_hash", "action_hash", ...}
```

## Assets

The skill uses bin-picking's asset bundle (the same pin), found the same way: `VECTOR_ENV_BUNDLE`, the `bundle/` of
this checkout, or `~/.cache/vector-env/assets/<version>`. Get it with `vector-env --skill bin-picking assets pull`.

## Tests

```bash
.venv/bin/python -m pytest skills/clutter-push
cd js && node --test skills/clutter-push/test/*.test.js
```

Tests that need the asset bundle skip with the reason when there is none.
