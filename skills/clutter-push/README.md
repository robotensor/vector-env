# Clutter push

Push and turn one part to its goal pose through a dense patch of other parts on an open table, without grasping it.
Skill id `clutter-push`.

The robot is bin-picking's: a UR10e arm with a 2-finger gripper, driven by the same phone controller and the same
control rows (20 per second: 6 joint targets and the grip). It stands at an open table (0.9 m x 1.2 m). A patch of
0.6 m x 0.6 m in front of it is filled with parts lying flat, packed at one of three densities; one of them is the
target. The target starts in the middle of the patch (0.3 m x 0.3 m); a green copy of it shows its goal, a position at
least 0.15 m away and a turn of at least 45°, also in the middle, with parts close round it. The copy collides with
nothing. Every scene passes a no-clean-path check: no way of the target from its start to its goal, around the patch
either, keeps clear of the other parts.

The spec is [spec.md](spec.md); the engine and its rules are vector-sim's `js/skills/clutter-push/`.

## The try

A try starts from the scene's settled state and ends at the first of:

| outcome | when |
|---|---|
| `success` | the target is within 50 mm and 0.1 rad of its goal (a symmetric part may face any of its matching ways), lying flat on the same face and at rest, for 0.5 s |
| `pinched` | both finger pads press the target from opposite sides in the same tick |
| `lifted` | the target rises more than 15 mm |
| `dropped` | a part (the target too) falls off the table |
| `disturbed` | another part moves more than 100 mm, more than 2 other parts move more than 30 mm, or another part tips over (its up axis more than 45° from vertical) |
| `timed_out` | 60 s passed, or the player gave up |
| `physics_error` | the simulation diverged |

These are the scene's settings now (`meta.config.rules` and env.yaml `task.time_limit_s`); each scene carries its
own. Hitting the table is counted (`table_hits`) but ends nothing.

## Scenes

```bash
.venv/bin/vector-env --skill clutter-push scene --seed 7 > scene.json         # the scene of seed 7
.venv/bin/vector-env --skill clutter-push scene --seed 7 --summary           # one line: id, target, goal, start
.venv/bin/vector-env --skill clutter-push scene --seed 7 --index 3           # the round's 4th scene of seed 7
.venv/bin/vector-env --skill clutter-push scene --seed 7 --draw '{"tier": 2}'
```

The same seed always gives the same scene. A seed whose draw cannot meet the constraints is refused (exit 2);
`--index` tries the next sub-seeds, up to 8, as a round does. What a draw may set, with the values now:

| setting | now |
|---|---|
| tiers | three densities, in turn over the seeds: the parts keep at least 30, 20 or 10 mm from each other (`tiers`, `gap`); up to 28 parts are drawn and the patch takes as many as fit, about 15, 17 or 19 (`tier` sets one) |
| the patch | x 0.35–0.95 m, y -0.3–0.3 m: every part's centre lies in it, every centre 0.35–1.0 m from the robot base |
| the target | a part on the target list (below) that can turn by 45° (it does not look the same turned by 45° or less), its start in x 0.5–0.8 m, y -0.15–0.15 m at any yaw |
| the goal | in the same region, at least 0.15 m from the start and 80 mm clear of the start's footprint, turned by 45° or more (modulo the target's symmetry); start and goal keep 15 mm from every other part, and at least one part comes within 30 mm of the goal |
| the other parts | parts on the clutter list at least 30 mm high and 60 mm wide, a shape class drawn first, no part twice |
| no clean path | see below; a layout that fails is drawn again (up to 6 times), then the next sub-seed |
| pile | `pile.parts` more parts resting on the others (now 0: a single layer) |
| edges | every footprint 50 mm in from the table's edges |
| `control` | an optional joint speed cap, as bin-picking's |
| `rules` | any rule threshold above |

The no-clean-path check: the table is cut into 2 mm cells; a disc inside the target's footprint (whatever its turn)
must not be able to go from the start to the goal through cells whose centres keep the disc's radius plus 10 mm from
every other part's footprint. So every way of the target to its goal comes within 10 mm of another part. The exact
check is in [spec.md](spec.md).

## The parts

The parts come from the asset bundle's library; the lists are `vector_env/skills/clutter_push/parts.json`, made by the
push test:

```bash
.venv/bin/python -m vector_env.skills.clutter_push.pushtest --workers 6     # writes parts.json
```

- Targets: chunky parts (now largest side 100–250 mm, smallest side at least 25 mm, middle side at least half the
  largest, 0.05–2 kg), one per unit. Each is laid flat on the table on each face and pushed by a finger-sized box:
  straight from four sides at its centre height, and off-centre from two sides. A face passes when the part rests
  still before the pushes and after each push it is still on that face, has not risen, has moved along the push (or
  turned the way the off-centre push turns it, without spinning away) and has stopped. A part that looks the same at
  every yaw is left out. Now 661 of 1,280 parts pass, on 1,032 of 2,560 faces.
- Other parts: now largest side 80–280 mm, smallest side at least 20 mm, middle side at least 0.4 of the largest,
  0.03–2.5 kg, one per unit; a part is listed on each face it rests still on. Now 2,153 of 2,678 parts.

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
