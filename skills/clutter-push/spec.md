# vector-env: clutter-push spec

The clutter-push environment: scenes, settings and the replay verifier. Skill id `clutter-push`. One part among
clutter in a crate is the target; it must be pushed and turned to its goal pose (x, y, yaw on the crate floor)
without grasping it, with the arm, gripper and control rows of bin-picking. The engine and its rules are vector-sim's
`js/skills/clutter-push/` (its spec holds the rules); this spec covers what this repository adds.

## 1. Files

| path | content |
|---|---|
| `vector_env/skills/clutter_push/__init__.py` | `ID = "clutter-push"`; imports nothing |
| `vector_env/skills/clutter_push/{assets,cli,compose,library,node,rules,scenes,settings,verifier}.py` | the modules |
| `vector_env/skills/clutter_push/env.yaml` | the task (`time_limit_s`), the draw and the asset pin |
| `vector_env/skills/clutter_push/config.yaml` | the cell: physics, control, limits, library minimums, fill, shape tests, rules |
| `js/skills/clutter-push/src/env.js` | settle, restore and verify on the vector-sim engine |
| `js/skills/clutter-push/bin/` | `sim.mjs` (`ping`, `settle`, `verify`) and `verifier.mjs` (`ping`, `pin`, `prepare`, `probe`, `verify`): the processes Python talks to, one JSON line per message |
| `js/skills/clutter-push/test/env.test.js` | the Node tests |
| `skills/clutter-push/tests/` | the Python tests, `conftest.py` and `data/logs.json` |
| `skills/clutter-push/README.md`, `spec.md` | the documentation |

The skill copies what it needs from bin-picking (assets, library, node, settings, the verifier) and imports nothing
from it; bin-picking's files are unchanged. There is no example and no expert harness: a play is the rows of the
phone controller.

## 2. Settings

env.yaml `task.time_limit_s` (now 120) is the time limit of a try: `meta.config.rules.try_s`.

env.yaml `draw` (a scene's draw is it with the `draw` overrides of a call over it; `target` and `goal` merge key by
key):

| key | now | meaning |
|---|---|---|
| `crate` | `xs` | the bundle crate the parts lie in |
| `crate_pose` | x 0.8, y 0, yaw 90° | where the crate stands (m, robot base frame) |
| `count` | [6, 15] | parts in the scene (one layer) |
| `kinds` | [2, 6] | part kinds among them |
| `size_mm`, `mid_mm`, `thin_mm`, `mass` | [40, 130], 20, 6, [0.03, 0.8] | which library parts may be drawn: largest side, middle side at least, smallest side at least, mass (kg) |
| `target.size_mm`, `.mid_mm`, `.thick_mm` | [50, 130], 35, [10, 60] | which parts may be the target: largest side, middle side at least, smallest side |
| `target.support` | 0.3 | the target stands on a face: share of its footprint under its lowest 0.5 mm, at least |
| `target.wall_clear` | 0.03 | the target's start keeps this much from the walls (m) |
| `target.max_tilt` | 0.1 | after settling the target lies flat: its up axis within this of vertical (rad) |
| `goal.min_dist` | 0.1 | the goal is at least this far from the start (m) |
| `goal.min_yaw` | 0.5 | and turned at least min(this, 0.8 π / sym) from it (rad) |
| `goal.margin` | 0.02 | the goal footprint keeps this much from the walls (m) |
| `goal.clear` | 0.015 | the goal footprint keeps this much from every other part's (m) |
| `goal.reach` | [0.45, 1.05] | start and goal within this horizontal distance of the robot base axis (m) |
| `goal.tries` | 400 | goal draws before the scene is refused |
| `control` | none | optional: `max_joint_speed` (rad/s, one or 6 numbers), as bin-picking's |
| `rules` | none | optional: any key of config.yaml `rules` |

config.yaml `rules` (each scene carries them in `meta.config.rules`; vector-sim's spec says what each does):
`pos_tol` 0.05 m, `yaw_tol` 0.1 rad, `flat_tol` 0.2 rad, `hold_s` 0.5 s, `rest_speed` 0.02 m/s, `rest_spin`
0.3 rad/s, `lift_dz` 0.015 m, `pinch_cos` -0.5, `disturb_m` 0.03 m, `inside_above_rim` 0.6, `crate_hit_force` 75 N.

config.yaml `fill` (the single layer): `margin` 0.01 m from the walls, `spacing` 0.012 m between the bounding circles
of the footprints, at most `floor_fill_max` 0.55 of the floor, `tries_per_part` 400, `restarts` 25, `lift_gap`
0.002 m drop, then the settle: up to `settle_max_ticks` 120, at rest below `rest_speed` 0.01 m/s for `rest_ticks` 6.

config.yaml `shape` (the target tests, on a `grid` 0.002 m): `support_dz` 0.0005 m, and two poses of a part match
when their top and bottom surfaces agree within `sym_dz` 0.003 m on all but `sym_share` 0.06 of the grid.

## 3. Scene

```
scenes.generate(seed, draw=None, *, settings=None, bundle=None) -> dict
scenes.draw_scene(seed0, draw=None, *, tries=SEED_TRIES, ...) -> (scene | None, last error)
scenes.draw_index(seed, index, draw=None, *, salt="", tries=SEED_TRIES, ...) -> (scene | None, last error)
scenes.seed_for(seed, index, salt="") -> int      # sha256 of f"{salt}:{seed}:{index}", first 6 bytes
scenes.settings_for(seed, draw=None, bundle=None) -> dict
scenes.scene_digest(scene) -> str                 # sha256 of the KEYS as canonical JSON
scenes.verify(scene, bundle=None) -> bool         # the checkpoint restores to state_hash
```

`SEED_TRIES` is 8: `draw_scene` tries seed0, seed0 + 1, ... and returns the first scene that meets every constraint.
The same seed, draw and bundle give the same scene, byte for byte.

The draw of a seed (`settings_for`, generator `[seed, 0xC1A7]`): the count, the number of kinds, the first kind among
the parts that may be the target, the others among the parts the draw allows, the counts per kind. `compose` then
(generators keyed by the seed):

1. lays every part flat (its smallest extent vertical, face up or down, at a random yaw) and places them largest first at random spots of
   the crate floor (`fill`); when they do not fit, one copy of the most numerous kind is dropped, down to
   `count[0]` parts;
2. picks the target among the parts that fit `target` (sizes, support, not round, clear of the walls, start within
   `reach`), preferring the first kind, and finds its symmetry `sym`: 4, 6, 2 or 1 (the turns under which its shape
   matches itself); a round part (matching itself at 45° and 30°) is never the target;
3. draws the goal (`goal`), and adds the marker: a body `goal` with a geom `goal_marker`, the target's mesh at the goal
   pose, which collides with nothing.

vector-sim then settles the scene (`settle`). The scene is refused (`SceneError`) when a part left the crate, the
parts do not come to rest, the target does not lie flat, it came to rest nearer than `min_dist` or `min_yaw` to its
goal, or another part came to rest on the goal (closer than `goal.clear` less 2 mm).

The scene (`KEYS`): `scene_id` (`p<seed>-<state_hash[:8]>`), `seed`, `xml`, `meta`, `checkpoint`, `state_hash`,
`target` (the part index), `goal` (`x`, `y`, `yaw`), `env` (`version`, `assets_version`, `assets_sha256`), and `push`
(`start` {x, y, yaw}, `dist_m`, `dyaw_rad`, `sym`, `parts`). `meta` is `vector-scene/1` with `skill` `clutter-push`;
`meta.push` holds `target`, `type`, `ref`, `axis`, `up`, `sym`, `radius` and `goal` (`x`, `y`, `yaw`, `cos`, `sin`,
`pos`, `quat`); `meta.config` holds `physics`, `control`, `fill`, `rules`, `cell`, `shape`.

## 4. Verify

```
verifier.verify(scene, rows, *, time_limit_s=None, hold=False, claim=None, every=1, marks=False, bundle=None) -> dict
verifier.probe(scene, ticks=40, every=5, bundle=None) -> dict
verifier.prepare(scene, bundle=None) -> bool
verifier.pin(bundle=None) -> {skill, sim, code, mujoco, wasm}
verifier.rows_hash(rows), chain_seed(nonce, session, scene_id), chain_next(prev, k, a, b, sh, rows)
```

`verify` replays the rows (7 per tick: 6 joint targets, the grip) from the scene's checkpoint and gives
`vector-verify/1`: `ok`, `reason`, `detail`, `outcome`, `success`, `part`, `tick`, `t`, `rows`, `used`, `extra`,
`held`, `budget`, `state_hash`, `action_hash`, `divergence`, `checked` and the metrics `tcp_path_m`,
`joint_path_rad`, `crate_hits`, `max_move_m`, `max_lift_m`, `goal_dist_m`, `goal_yaw_rad`.

- The budget is the time limit (`time_limit_s`, else the scene's `rules.try_s`) in ticks; a longer log is refused
  `over_budget`. Unreadable rows: `malformed`. With `claim.in_range` a row outside the actuator range is
  `out_of_range`.
- Without `hold`, a log must end at its verdict: no verdict is `no_verdict`, rows after it are
  `rows_after_verdict`. With `hold` the last row is held until the verdict.
- A claim may give `marks` (`[[tick, state_hash], ...]`), `action_hash`, `outcome`, `tick` and the final
  `state_hash`; the first that differs makes `ok` false with `state_mismatch` (and `divergence`), `action_mismatch`,
  `outcome_mismatch` or `tick_mismatch`.
- A scene whose checkpoint does not give its `state_hash`, or whose `target` is not `meta.push.target`, is refused.

`rows_hash` and the chain are `vector-actions/1` and `vector-console/1`, as bin-picking's.

## 5. Command

```
vector-env --skill clutter-push scene --seed N [--index I] [--draw JSON] [--summary] [--bundle DIR]
vector-env --skill clutter-push verify --scene FILE --rows FILE [--time-limit S] [--hold] [--claim JSON] [--bundle DIR]
vector-env --skill clutter-push pin [--bundle DIR]
```

Each prints one JSON line. `verify` exits 1 when `ok` is false. A refused scene, a missing bundle, an unreadable file
or a bad argument exits 2 with one line on stderr. The asset bundle is bin-picking's (the same pin); the skill has
no `assets` command.

## 6. Tests

- `skills/clutter-push/tests/conftest.py`: `HERE`, `ROOT`, `DATA`, `needs_bundle`, the session fixture
  `push_scenes` (seeds 2, 4, 6) and `scene_of`.
- `test_push_scenes.py`: the same seed gives the same scene and its recorded id and hash; the constraints hold over
  many seeds; the draw settings and their checks; `rules` and `control` reach `meta.config`; the shape tests and the
  footprint gap.
- `test_push_verifier.py`: the recorded logs replay to their outcome, tick and hashes (each rule fires on one log);
  a changed log is found; probe and pin; fixed `rows_hash` and chain vectors.
- `test_push_cli.py`: the commands and their exit codes.
- `js/skills/clutter-push/test/env.test.js`: settle, restore, verify and probe in Node, on vector-sim's fixtures.
