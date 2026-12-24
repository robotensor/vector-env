# vector-env: bin-picking spec

The bin-picking environment, shared by every bin-picking leaf: scenes, asset bundle, rules, the
`vector-expert/2` and `/3` harness, the replay verifier, the asset builder and the example expert. Skill id `bin-picking`.

## 1. Files

| path | content |
|---|---|
| `vector_env/skills/bin_picking/__init__.py` | `ID = "bin-picking"`; imports nothing |
| `vector_env/skills/bin_picking/{assets,cli,compose,harness,library,node,policy,rules,scenes,settings,verifier}.py` | the modules |
| `vector_env/skills/bin_picking/env.yaml`, `config.yaml` | task, draw, harness and asset pin; cell physics and rules |
| `vector_env/skills/bin_picking/build/` | the asset builder (`__init__`, `__main__`, `cell`, `demo`, `meshes`, `units`, `usd`, `materials.yaml`) |
| `js/skills/bin-picking/src/` | `coordinator.js`, `env.js`, `index.js`, `io.js`, `trace.js`, `verifier.js` |
| `js/skills/bin-picking/bin/` | `sim.mjs`, `harness.mjs`, `verifier.mjs` (the processes Python talks to) |
| `js/skills/bin-picking/test/` | `env.test.js`, `verifier.test.js`, `fake_expert.mjs`, `fixtures/pick.json` |
| `skills/bin-picking/example/` | the example expert: `solve.mjs`, `package.json`, `package-lock.json`, `Dockerfile`, `README.md` |
| `skills/bin-picking/tests/` | Python tests, their `conftest.py`, helpers and `data/` |
| `skills/bin-picking/README.md` | the environment's documentation |

Modules moved together from `vector_env/`, so relative imports between them are unchanged. The package version is
`vector_env.__version__`.

## 2. Names callers use

Joint speed: `scenes.expert_draw()` (env.yaml `expert_draw`, the draw overrides of Expert scenes, now
`control.max_joint_speed` of a UR10e: 2.0944, 2.0944, 3.1416, 3.1416, 3.1416, 3.1416 rad/s); `compose.control_settings`
and `CONTROL_KEYS` check a draw's `control`, which goes into the scene's settings and `meta.config.control`; a draw
without it makes the same scenes as before. In JS, `limits(cell)` adds `max_joint_speed` when the scene has it, and
`appliedRows(cell, flat, q0)` applies it from the start targets `q0`.

These names and their behaviour are unchanged (old and new import paths, see the repository spec):

- `scenes`: `generate`, `draw_index`, `draw_scene`, `seed_for`, `SEED_TRIES`, `env_info`, `scene_cache_root`,
  `KEYS`, `SceneError`.
- `harness`: `run`, `arun`, `replay`, `trace`, `compare`, `summary`, `action_hash`, `act_error`, `docker_argv`,
  `docker_defaults`, `docker_check`, `ensure_image`, `pull`, `image_size`, `manifest_size`, `remove_image`,
  `prepare`, `scene_file`, `stderr_path`, `check_replay`, `CTRL`, `EMPTY_ACTION_HASH`, `HarnessError`,
  `DockerUnavailable`, `ImageMissing`, `PullFailed`, `ImageTooLarge`, `ReplayMismatch`, `ChannelClosed`,
  `Reconnected`; added for claims: `check_claim`, `wire_result`, `claim_task`, `encode_rows`, `decode_rows`,
  `CLAIM_KEYS`, `CLAIM_PICK_KEYS`. Every result gains `act_rows`, `dropped_ctrl` and `expert_s` (pile picks too);
  a pile pick also has `action_hash` and `rows_sent` (the rows the expert sent while it was current). A claim
  (`wire_result`) has no `ctrl`, `n`, `act_rows` or `dropped_ctrl`: its proof of the actions is the hashes.
- `rules`: `OUTCOMES`, `EXPERT_OUTCOMES`, `INFRA_OUTCOMES`, `HARNESS_OUTCOMES`, `defaults`, `task`; added for pile
  scenes: `PILE_OUTCOMES` (`multi_pick` in place of `wrong_part`), `TARGET_CLASSES`, `METRICS`, `SCENE_DONE` (`done`), `scene_mode`, `scene_picks`,
  `defaults(mode)`, `score_settings`, `score`, `pick_score` (a pick with an out -1, a picked target 1 - 0.5 x
  min(1, t / limit), else 0), `picks_of`, `total` (the sum of all pick scores over the planned picks),
  `PHYSICS_ERROR` (`physics_error`: a counted scene outcome, not infra; that pick scores 0, -1 with an out, the
  earlier picks count).
- `assets`: `find`, `ensure`, `bundle_dir`, `cache_root`, `info`, `pull`, `pack`, `write_manifest`, `resolve`,
  `ensure_pin`, `check_pin`, `pin_dir`, `for_scene`, `MISSING`,
  `AssetsError`, `ROOT`, `FORMAT`; logger name `vector_env.assets`.
- `verifier`: `verify`, `verify_result`, `probe`, `prepare`, `pin`, `rows_hash`, `chain_seed`, `chain_next`,
  `reset`, `FORMAT`, `CHAIN_FORMAT`. `verify(..., teleop=None)` checks that the phone made the rows, as clutter-push's
  (`not_driven`, `teleop_tick`; `js/skills/bin-picking/src/verifier.js` `teleopCheck`).
- `node`: `NodeProc`, `SimError`, `SimCrashed`, `sim`, `close_thread_sims`.
- `settings`: `env_config`, `cell_config`, `js_dir`, `node`, `HERE`, `ROOT`.
- `cli`: `main`, `report`, `infra_problem`, `draw_scenes`, `scene_cache`, `write_traces`, `EvalError`.
- `compose`: `compose`, `SceneError`; `policy`: `view`, `request`, `rows`, `post`, `PolicyUnavailable`,
  `PolicyRefused`.

Module-level names that callers patch stay module-level and are read at call time: `assets.ROOT`,
`scenes.generate`, `harness.arun`, `harness.run`, `cli.draw_scenes`.

## 3. Paths

- `settings.HERE` is this package's folder; `settings.ROOT` is the checkout root (`HERE.parents[2]`).
- `settings.js_dir()` is `VECTOR_ENV_JS`, else `ROOT / "js"` (the `@vector/env` package root).
- `NodeProc(script, ...)` runs `<js_dir>/skills/bin-picking/bin/<script>`, else `<js_dir>/bin/<script>` when the
  first does not exist; the process's working folder is `<js_dir>`.
- The bundle is found as before: `VECTOR_ENV_BUNDLE` (or `VECTOR_SIM_BUNDLE`), `<ROOT>/bundle`, then
  `VECTOR_ENV_CACHE/<version>` (default `~/.cache/vector-env/assets/<version>`).
- A call that names another bundle (`bundle=` a folder or a pin `{version, sha256, source}`) uses only that one; a
  pin's cache folder is `VECTOR_ENV_CACHE/<version>~<sha256[:16]>`. Node processes get the folder in
  `VECTOR_ENV_BUNDLE` and `VECTOR_SIM_BUNDLE`; there is one simulator process per bundle and thread and one verifier
  pool per bundle.
- `settings` reads `env.yaml` and `config.yaml` from `HERE`; `build/cell.py` reads `build/materials.yaml` beside it.
- `build.SOURCES` names modules relative to the `build` package (`.usd`, `.demo`); `build/units.py` re-executes
  `python -m vector_env.skills.bin_picking.build` with `ROOT` on `PYTHONPATH`. Its "give its input with --src"
  message names `vector_env/skills/bin_picking/build/<name>.py`.
- `python -m vector_env.build` stays the name the builder's own help (`usage: python -m vector_env.build ...`) and
  the asset index hints of `library.py` give.
- The JS tests set `VECTOR_ENV_DIR` to the checkout root when it is unset.

## 4. Changes

- The verifier's Node processes are the class `verifier.Workers`, reached through `verifier.workers()`.
- `policy` has no format constant. The policy call is `POST <url>/v1/act` with the body of section 6.
- In `compose` the parts a random group draws from are `candidates`; in `build/units.py` the process set is
  `workers`.
- `rules.task(time_limit_s, human_factor=None)`: without `human_factor` the human limit is env.yaml
  `task.human_limit_s` (20 s), at least `time_limit_s`; env.yaml has no `task.human_factor`.
- `scenes.generate` refuses a pile scene whose fill level is outside `rain.level_range` ± `rain.level_tol`
  (0.5–0.667 ± 0.02 of the crate depth), as it refuses one outside `rain.count_range` (50–150 parts); `draw_index`
  and `draw_scene` then try the next seed.
- Pile scenes carry `meta.fill.bury.undo_failed: true` (config.yaml `rain.bury.undo_failed`): when the bury's last
  try fails, the fill goes back to the pile the rain left (the bury parts stay out of the bin). Scenes without the key
  fill as before.

## 5. Example expert

- `skills/bin-picking/example/package.json`: `"@vector/sim": "file:../../../../vector-sim/js"` (vector-sim beside
  this checkout); `package-lock.json` regenerated.
- `Dockerfile`: `ARG VECTOR_SIM_GIT=https://github.com/robotensor/vector-sim`, `ARG
  VECTOR_SIM_REF=bin-picking-expert-r4`; fetches vector-sim at the ref into `/vector-sim` and runs `npm ci` in its
  `js/`; `WORKDIR /x/skills/bin-picking/example`; copies `package.json`, `package-lock.json` and `*.mjs`; `npm ci
  --omit=dev`; `ENV VECTOR_SIM_BUNDLE=/bundle HOME=/tmp`; `USER 65534:65534`; `ENTRYPOINT ["node", "solve.mjs"]`.
- `solve.mjs` sends the same rows for the same messages; it also runs the `vector-expert/3` loop (on each `pick`
  message with a next pick it sends the same blind motion again, from the arm's pose in that message).

## 6. Protocols

- `vector-expert/2`: unchanged (messages, limits, action hash, docker command) for every scene that is not a pile.
- `vector-expert/3`: pile scenes (`meta.config.rules.mode == "pile"`), several picks per scene, as the README says:
  `start` gains `pick`/`picks`, `state` gains `pick`, a `pick` message follows each pick's verdict, `end` (outcome
  `done`) follows the last. `max_rows` and the row budget are per pick; the wall budget is `wall_s` of expert time per pick (`wall_s` × picks per scene; `harness.safety_s` caps elapsed time, infra); the
  action hash covers every row of the scene. Results add `picks` and the scene totals; `replay`, `trace` and the
  verifier replay the whole scene from its concatenated rows (a pick ends at its verdict, the next row starts the
  next pick).
- Policy calls of a `/3` scene: after a `pick` message the call count starts again and `target` is the next pick's.
- Policy calls: the body is `episode`, `call`, `call_in_try`, `meta` (only `camera`, `config`, `crate`, `net`,
  `robot`, `table`, `tick_s`), `target`, `obs`, `qpos` (robot joints only) and `state`. Answers and outcomes are
  unchanged.

## 7. Tests

- `skills/bin-picking/tests/conftest.py`: `HERE` (that folder), `ROOT` (checkout root), `needs_bundle`, `fake(mode,
  *extra)`, the session fixtures `scenes3` and `scene`, and an autouse fixture setting `VECTOR_ENV_SCENE_CACHE` to a
  temporary folder.
- `data/solved.json` replays give the recorded results.
- `tests/test_layout.py` (shared, repository spec section 7) checks that each old path is the same object as its new
  module, that `python -m vector_env.build --help` works, that the package data includes both YAML files, and that
  `vector_env/env.yaml` reads the same as `skills/bin_picking/env.yaml`.
