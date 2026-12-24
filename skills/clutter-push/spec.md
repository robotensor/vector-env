# vector-env: clutter-push spec

The clutter-push environment: scenes, settings and the replay verifier. Skill id `clutter-push`. One part in a dense
patch of parts lying flat on an open table is the target; it must be pushed and turned to its goal pose (x, y, yaw
on the table) through the other parts, which leave it no clean way, without grasping it, with the arm, gripper and control rows of bin-picking. The engine and its rules are vector-sim's
`js/skills/clutter-push/` (its spec holds the rules); this spec covers what this repository adds.

## 1. Files

| path | content |
|---|---|
| `vector_env/skills/clutter_push/__init__.py` | `ID = "clutter-push"`; imports nothing |
| `vector_env/skills/clutter_push/{assets,cli,compose,library,node,rules,scenes,settings,verifier}.py` | the modules |
| `vector_env/skills/clutter_push/pushtest.py` | the push test that writes `parts.json` (section 3) |
| `vector_env/skills/clutter_push/parts.json` | the parts a scene may draw: the target list and the clutter list |
| `vector_env/skills/clutter_push/env.yaml` | the task (`time_limit_s`), the draw and the asset pin |
| `vector_env/skills/clutter_push/config.yaml` | the cell: physics, control, the table, limits, fill, rules, the symmetry test and the push test |
| `js/skills/clutter-push/src/env.js` | settle, restore and verify on the vector-sim engine |
| `js/skills/clutter-push/bin/` | `sim.mjs` (`ping`, `settle`, `verify`) and `verifier.mjs` (`ping`, `pin`, `prepare`, `probe`, `verify`): the processes Python talks to, one JSON line per message |
| `js/skills/clutter-push/test/env.test.js` | the Node tests |
| `skills/clutter-push/tests/` | the Python tests, `conftest.py`, `data/logs.json` and `data/task2.json.gz` |
| `skills/clutter-push/README.md`, `spec.md` | the documentation |

The skill copies what it needs from bin-picking (assets, library, node, settings, the verifier) and imports nothing
from it; bin-picking's files are unchanged. There is no example and no expert harness: a play is the rows of the
phone controller.

## 2. Settings

env.yaml `task.time_limit_s` (now 60) is the time limit of a try: `meta.config.rules.try_s`. env.yaml `task.version`
(now 3: the dense patch; 2 was the open table with 4, 8 or 12 parts) goes into every scene's `env.task`; a server
takes the scenes of another task out of play. Scenes of an earlier task keep replaying as they were: a scene carries
its whole model, checkpoint and rules.

env.yaml `draw` (a scene's draw is it with the `draw` overrides of a call over it; `place`, `goal`, `block`, `pile`
and `clutter` merge key by key, `tiers` is replaced whole):

| key | now | meaning |
|---|---|---|
| `tiers` | `{parts: 28, gap: 0.03}`, `{parts: 28, gap: 0.02}`, `{parts: 28, gap: 0.01}` | the density levels: `tiers[seed mod 3]`, so they take turns over the seeds. `parts`: parts drawn for the layer (the target among them); `gap`: the least gap between two parts' footprints (m) |
| `tier` | none | optional: one tier (an index of `tiers`) for every seed |
| `clutter.min_height` | 0.03 | a part other than the target is at least this high lying flat (its smallest side, m) |
| `clutter.min_width` | 0.06 | ... and at least this wide (its second side, m) |
| `place.patch` | x [0.35, 0.95], y [-0.3, 0.3] | the work area: every footprint centre lies in it (m, robot base frame) |
| `place.region` | x [0.5, 0.8], y [-0.15, 0.15] | where the target's start and its goal (footprint centres) may be |
| `place.reach` | [0.35, 1.0] | every centre within this horizontal distance of the robot base axis (m) |
| `place.edge` | 0.05 | every footprint keeps this much from the table's edges (m) |
| `place.tries` | 300 | spot draws per part (the start and each part of the layer) |
| `goal.min_dist` | 0.15 | the goal is at least this far from the start (m) |
| `goal.apart` | 0.08 | the goal's footprint keeps this much from the start's (m) |
| `goal.turn` | 0.785398 (45°) | the goal is turned from the start by at least this much, modulo the target's symmetry (rad) |
| `goal.clear` | 0.015 | the start and goal footprints keep this much from every other part's (m) |
| `goal.near` | 0.03 | at least one other part's footprint comes this close to the goal's (m) |
| `goal.tries` | 400 | goal draws per layout |
| `block.grid` | 0.002 | the cell of the no-clean-path check (m) |
| `block.margin` | 0.01 | the margin of the no-clean-path check (m) |
| `block.layouts` | 6 | layouts drawn before the scene is refused |
| `pile.parts` | 0 | parts drawn to rest on the others (0: a single layer) |
| `pile.tries` | 200 | spot draws per piled part |
| `control` | none | optional: `max_joint_speed` (rad/s, one or 6 numbers), as bin-picking's |
| `rules` | none | optional: any key of config.yaml `rules` |

config.yaml `cell`: the table top x [0.3, 1.2], y [-0.6, 0.6] m, its surface at z 0, 0.04 m thick; the floor at
z -0.75 m.

config.yaml `rules` (each scene carries them in `meta.config.rules`; vector-sim's spec says what each does):
`pos_tol` 0.05 m, `yaw_tol` 0.1 rad, `flat_tol` 0.2 rad, `hold_s` 0.5 s, `rest_speed` 0.02 m/s, `rest_spin`
0.3 rad/s, `lift_dz` 0.015 m, `pinch_cos` -0.5, `disturb_m` 0.03 m, `table_hit_force` 75 N, `tip_cos` -2 (off),
`disturb_count_m` 0 (off), `disturb_count_max` 0. env.yaml `draw.rules` sets the task-3 rules over them (now):
`disturb_m` 0.10 m, `disturb_count_m` 0.03 m, `disturb_count_max` 2, `tip_cos` 0.707.

config.yaml `fill`: every part is put `lift_gap` 0.002 m above the table at once, then the settle: up to
`settle_max_ticks` 120, at rest below `rest_speed` 0.01 m/s for `rest_ticks` 6.

## 3. Scene

```
scenes.generate(seed, draw=None, *, settings=None, bundle=None) -> dict
scenes.draw_scene(seed0, draw=None, *, tries=SEED_TRIES, ...) -> (scene | None, last error)
scenes.draw_index(seed, index, draw=None, *, salt="", tries=SEED_TRIES, ...) -> (scene | None, last error)
scenes.seed_for(seed, index, salt="") -> int      # sha256 of f"{salt}:{seed}:{index}", first 6 bytes
scenes.tier_for(seed, draw=None) -> int            # the tier: seed mod 3, or the draw's `tier`
scenes.count_for(seed, draw=None) -> int           # the tier's `parts` (drawn for the layer)
scenes.settings_for(seed, draw=None, bundle=None) -> dict
scenes.scene_digest(scene) -> str                 # sha256 of the KEYS as canonical JSON
scenes.verify(scene, bundle=None) -> bool         # the checkpoint restores to state_hash
```

`SEED_TRIES` is 8: `draw_scene` tries seed0, seed0 + 1, ... with seed0's tier and returns the first scene
that meets every constraint. The same seed, draw and bundle give the same scene, byte for byte.

The parts (`parts.json`, written by `python -m vector_env.skills.clutter_push.pushtest`; config.yaml `push_test`):

- `targets`: id -> {face: symmetry order}. The candidates are the library parts with largest side 100–250 mm,
  smallest side at least 25 mm, middle side at least half the largest and 0.05–2 kg, the first id of each unit. Each
  is laid flat on the open table (its smallest extent vertical) on each face, settles for 1.5 s, then from that state
  is pushed six times by a mocap box of 20 x 16 x 40 mm (a closed finger) at the part's centre height: straight from
  +x, -x, +y and -y through its footprint centre, and off-centre (0.6 of its half width) along +x and +y. The finger
  comes 30 mm, pushes 100 mm at 0.1 m/s, holds 0.2 s, backs off 50 mm and leaves; the part then has 1 s. A face
  passes when the part rested still (below 5 mm/s and 0.05 rad/s, tilt under 0.1 rad) and every push passes: tilt at
  most 0.3 rad during it and 0.1 rad at the end, rise at most 10 mm, at rest at the end (0.01 m/s, 0.1 rad/s), at most
  20 mm of sliding after the hold; a straight push moves it at least 40 mm within 35° of the push and turns it at most
  0.6 rad; an off-centre push turns it the way it pushes by 0.05–1.5 rad. A face whose shape matches itself turned
  by 45° and by 30° (round: its yaw cannot be seen) fails. The symmetry order (4, 6, 2 or 1) is the largest turn under
  which the part's top and bottom surfaces (sampled by rays on a 3 mm grid) agree within 3 mm on all but 6% of the
  points. Now 661 of 1,280 candidates pass, on 1,032 of 2,560 faces.
- `clutter`: class -> id -> faces. The candidates are the library parts with largest side 80–280 mm, smallest side at
  least 20 mm, middle side at least 0.4 of the largest and 0.03–2.5 kg, one per unit; a face is listed when the part
  rests still on it as above. Now 2,153 of 2,678 candidates.
- The file also records the test settings, the counts tested and passed and why faces failed. The same bundle and
  settings give the same file.

The draw of a seed (`settings_for`, generator `[seed, 0xC1A7]`): its tier (`tier_for`); the target among the
`targets` faces whose symmetry lets them turn by `goal.turn` + 0.05 rad (pi / sym at least that: now symmetry 1 or
2) and one of those faces; then each other part (the tier's `parts` - 1, then `pile.parts`) by a shape class of
`clutter`, then a part of that class not drawn yet, at least `clutter.min_height` high and `clutter.min_width` wide,
and one of its faces. The settings are `parts` ([{id, face}], the first is the target, the last `pile.parts` are the
piled ones), `robot_q`, `push` (`place` with the tier's `gap`, `goal`, `block`, `pile`) and optionally `control` and
`rules`; `compose` refuses a target that is not on the target list on that face or cannot turn by `goal.turn`.
`compose` then (generator `[seed, 0x7AB1E]`) draws a layout, up to `block.layouts` times, the generator going on:

1. the target flat on its face at a random yaw at a random spot of `region` where its footprint fits;
2. the goal: a footprint centre in `region` at least `min_dist` from the start, its footprint `apart` from the
   start's, turned from the start's yaw by a random amount from `turn` + 0.05 rad to pi / sym, either way;
3. the layer: the other parts, largest first, each flat on its face at the best of `place.tries` random spots of
   `patch` and yaws whose footprint keeps the tier's `gap` from every other part's and `goal.clear` from the start's
   and goal's footprints. Best is the spot whose smallest margin over those limits is least, so the first parts close
   round the start and the goal and the others pack outwards from them until the patch is full. A part with no
   such spot is left out of the scene;
4. the pile (only when `pile.parts` > 0): each piled part over a random part of the layer (not the target), its
   footprint centre within half that part's footprint radius of its centre, at a random yaw, its footprint
   `goal.clear` + 0.02 m from the start's and goal's and `gap` from the other piled parts', put `lift_gap` above the
   highest part its footprint overlaps; one with no place in `pile.tries` draws is left out;
5. the checks: the no-clean-path check below passes and at least one other footprint comes within `goal.near` of
   the goal's. Else the next layout is drawn; after `block.layouts` layouts the scene is refused;
6. the marker: a body `goal` with a geom `goal_marker`, the target's mesh at the goal pose, which collides with
   nothing.

Every footprint keeps `edge` from the table's edges and every centre is within `reach`. The scene holds the parts
that found a place, in the order of the settings; `meta.settings` are the settings as drawn. vector-sim then settles
the scene (`settle`). The scene is refused (`SceneError`) when a part left the table, the parts do not come to rest,
the target does not lie flat, it came to rest nearer than `min_dist` (less 1 cm) to its goal or turned less than
`turn` from it, another part came to rest on the goal (closer than `goal.clear` less 2 mm) or none within
`goal.near` of it, or the settled footprints fail the no-clean-path check.

The no-clean-path check (`compose.no_clean_path`), on footprints (the convex hull of a part's collision hulls seen
from above):

- The table top is cut into square cells of side `block.grid`; a cell whose centre lies inside another part's
  footprint is blocked.
- rho is the radius of a disc inside the target's footprint: the largest distance from a cell centre inside it to the
  nearest cell centre outside it, less one cell (never more than the true inscribed radius). s and g are the centres
  of such discs at the start and at the goal.
- A cell is free when the distance from its centre to the nearest blocked cell centre is more than
  rho + `block.margin` - `block.grid`. Every point where the disc keeps more than `margin` from every other footprint
  then lies in a free cell, and a continuous way of such points passes through 8-neighbouring free cells.
- The check passes when s and g are free and no chain of 8-neighbouring free cells joins them. Since the disc lies
  inside the target whatever its turn, every way of the target from its start to its goal comes within `margin` of
  another part: there is no clean path, around the patch either.

The scene (`KEYS`): `scene_id` (`p<seed>-<state_hash[:8]>`), `seed`, `xml`, `meta`, `checkpoint`, `state_hash`,
`target` (the part index), `goal` (`x`, `y`, `yaw`), `env` (`version`, `task`, `assets_version`, `assets_sha256`), and
`push` (`start` {x, y, yaw}, `dist_m`, `dyaw_rad`, `sym`, `parts`, `pile` (piled parts), `near` (parts within
`goal.near` of the goal), `radius` (rho of the check)). `meta` is `vector-scene/1` with `skill`
`clutter-push`; `meta.table` holds `x`, `y` (the top's sides), `z` (its surface), `thickness` and `floor_z`;
`meta.push` holds `target`, `type`, `ref`, `axis`, `up`, `sym`, `radius`, `pile` and `goal` (`x`, `y`, `yaw`, `cos`, `sin`,
`pos`, `quat`); `meta.config` holds `physics`, `control`, `fill`, `rules`, `cell`.

## 4. Verify

```
verifier.verify(scene, rows, *, time_limit_s=None, hold=False, claim=None, every=1, marks=False, bundle=None, teleop=None) -> dict
verifier.probe(scene, ticks=40, every=5, bundle=None) -> dict
verifier.prepare(scene, bundle=None) -> bool
verifier.pin(bundle=None) -> {skill, sim, code, mujoco, wasm}
verifier.rows_hash(rows), chain_seed(nonce, session, scene_id), chain_next(prev, k, a, b, sh, rows)
```

`verify` replays the rows (7 per tick: 6 joint targets, the grip) from the scene's checkpoint and gives
`vector-verify/1`: `ok`, `reason`, `detail`, `outcome`, `success`, `part`, `tick`, `t`, `rows`, `used`, `extra`,
`held`, `budget`, `state_hash`, `action_hash`, `divergence`, `checked` and the metrics `tcp_path_m`,
`joint_path_rad`, `table_hits`, `max_move_m`, `max_lift_m`, `goal_dist_m`, `goal_yaw_rad`.

- The budget is the time limit (`time_limit_s`, else the scene's `rules.try_s`) in ticks; a longer log is refused
  `over_budget`. Unreadable rows: `malformed`. With `claim.in_range` a row outside the actuator range is
  `out_of_range`.
- Without `hold`, a log must end at its verdict: no verdict is `no_verdict`, rows after it are
  `rows_after_verdict`. With `hold` the last row is held until the verdict.
- A claim may give `marks` (`[[tick, state_hash], ...]`), `action_hash`, `outcome`, `tick` and the final
  `state_hash`; the first that differs makes `ok` false with `state_mismatch` (and `divergence`), `action_mismatch`,
  `outcome_mismatch` or `tick_mismatch`.
- A scene whose checkpoint does not give its `state_hash`, or whose `target` is not `meta.push.target`, is refused.
- `teleop` (`{ticks, samples}`: the console's tick records as base64 float64, 4 a tick, and the phone samples the server
  relayed as `[[n, sample], ...]`) checks before the replay that the phone made the rows: vector-sim's `teleopRows`
  from the scene's checkpoint, on an IK of its own. A row it does not make, or a tick that takes a sample not given
  (or an older one than the tick before), is `not_driven`; records that do not fit the rows are `malformed`; both
  give `teleop_tick`, the tick where the check stopped.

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
  `push_scenes` (seeds 3, 4, 5, 6: tiers 0, 1, 2 and 0), `scene_of` (a log's crafted `goal` and `rules` over its
  scene) and `task2` (`data/task2.json.gz`: the four task-2 scenes stored whole and the logs recorded on them).
- `test_push_scenes.py`: the same seed gives the same scene and its recorded id and hash; the constraints hold over
  many seeds (patch, region, gap, turn, goal neighbour, task 3); the tiers take turns; the draw settings and their
  checks; `rules` and `control` reach `meta.config`; the footprint gap; the no-clean-path check on drawn walls; pile
  mode.
- `test_push_parts.py`: `parts.json` is whole and comes from the bundle's candidates; the push test gives the listed
  result again for some parts that passed and some that failed; how a push is judged.
- `test_push_verifier.py`: the recorded logs replay to their outcome, tick and hashes (each rule fires on one log:
  `success`, `lifted`, `pinched`, `dropped` (with `disturb_m` 1 m and the tip and count rules off, so a part can be
  pushed off the table), `disturbed` (recorded under `disturb_m` 0.03 m, the tip and count rules off), `timed_out`); the task-2 logs replay on their stored scenes to their recorded verdicts; a changed log
  is found; probe and pin; fixed `rows_hash` and chain vectors.
- `test_push_cli.py`: the commands and their exit codes.
- `js/skills/clutter-push/test/env.test.js`: settle, restore, verify and probe in Node, on vector-sim's fixtures.
