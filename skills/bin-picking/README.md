# vector-env: bin-picking

The bin-picking environment: the scene generator, the versioned asset bundle, the task rules and the
`vector-expert/2` and `/3` step harness. The simulator (vector-sim) runs here, outside the expert; the expert runs as a
local command, a docker image with no network, or a remote process behind a message channel, and answers with
control rows step by step. Skill id `bin-picking`; its spec is [spec.md](spec.md).

| path | what |
|---|---|
| `vector_env/skills/bin_picking/` | the Python modules, `env.yaml` (task, draw, expert_draw, harness, asset pin), `config.yaml` (cell physics and rules), `build/` (the asset builder) |
| `js/skills/bin-picking/src/`, `js/skills/bin-picking/bin/` | the Node code and the processes Python talks to |
| [`example/`](example/README.md) | an almost blind example expert and its Dockerfile |
| `skills/bin-picking/tests/`, `js/skills/bin-picking/test/` | the Python and Node tests |

```mermaid
flowchart LR
  G["scenes.generate(seed)"] --> S["scene: xml, meta, checkpoint, state_hash, target"]
  A["assets.ensure()"] --> G
  S --> H["harness.run()"]
  H <-->|"vector-expert/2 or /3 (JSON lines)"| X["expert: command or docker --network none"]
  H <-->|"vector-expert/2 or /3 + scene_key"| C["remote expert: channel send/recv"]
  H --> R["per-scene results + action_hash"]
  R --> P["harness.replay()"]
  R --> K["harness.compare(a, b)"]
  R --> VF["verifier.verify: a person's or an expert's rows"]
```

## Setup

From the vector-env root (see the [repository README](../../README.md)):

```bash
git clone https://github.com/robotensor/vector-env && cd vector-env
scripts/setup.sh            # vector-sim next to this folder (cloned at the round tag if missing), .venv, Node parts, the asset bundle
```

`setup.sh` clones vector-sim at `VECTOR_SIM_REF`, the tag `ARG VECTOR_SIM_REF=` in `skills/bin-picking/example/Dockerfile`
(round 4: `bin-picking-expert-r4`): one pin, so local runs, the example image and the round's harness use the same
simulator. `VECTOR_SIM_REF=<tag, branch or sha>` overrides the pin, `VECTOR_SIM_GIT` the repository.

## Asset bundle

The asset bundle is pinned by `assets.version` and `assets.sha256` in `vector_env/skills/bin_picking/env.yaml` and
downloaded from `assets.source` or `VECTOR_ENV_ASSETS_SOURCE` (`hf://<repo>[@rev]` or a folder made by
`vector-env assets pack`). With no source set, setup finishes without a bundle and prints how to get it. Then:

```bash
VECTOR_ENV_ASSETS_SOURCE=<asset-source> .venv/bin/vector-env assets pull
.venv/bin/vector-env assets info [--verify]      # the folder in use (~/.cache/vector-env/assets/<version>), version, sha256
.venv/bin/vector-env assets dir                  # just the folder (exit 2 when there is none)
```

A folder source is what `vector-env assets pack --out <dir>` writes, one subfolder per version:

```
<dir>/<version>/assets.json      the manifest (its sha256 is assets.sha256)
<dir>/<version>/bundle.tar       the bundle's files
```

A bundle folder itself (the one with `manifest.json`, `robot/`, `library/`, ...) is not a source: use it with
`VECTOR_ENV_BUNDLE=<folder>`, or pack it first.

`assets pull` refuses a version that is not letters, digits, `.`, `_` and `-` (starting with a letter or digit, at
most 64 characters), a manifest path that is absolute or has `.`/`..`/empty segments, and an archive member the
manifest does not list; `assets info --verify` also reports files in the folder that the manifest does not list.
A version other than the pinned one has no sha256 to check its manifest against: the pull logs a warning.

Where the bundle is looked for, in order (the one rule every tool and test suite of the Vector repos uses):

1. `VECTOR_ENV_BUNDLE` (or `VECTOR_SIM_BUNDLE`), a bundle folder;
2. `<vector-env>/bundle`, a bundle folder in this checkout (gitignored);
3. `VECTOR_ENV_CACHE/<version>` (default `~/.cache/vector-env/assets/<version>`), where `assets pull` puts it;
   `<version>` is `VECTOR_ENV_ASSETS_VERSION` or `assets.version`.

`VECTOR_ENV_CACHE` moves the download cache. `scene`, `run` and `replay` all need the bundle; without one they
print one line saying how to get it and exit 2. In Python, `assets.find()` returns the folder or `None`; in
JavaScript, `findBundle()` from `@vector/sim/bundle.js` follows the same order (it reads `assets.version` from
`vector_env/skills/bin_picking/env.yaml` of `VECTOR_ENV_DIR`, default `../vector-env` beside vector-sim).

```mermaid
flowchart LR
  E["VECTOR_ENV_BUNDLE / VECTOR_SIM_BUNDLE"] -->|"else"| D["vector-env/bundle"]
  D -->|"else"| C["VECTOR_ENV_CACHE/version"]
  S["VECTOR_ENV_ASSETS_SOURCE: pack folder or hf://"] -->|"assets pull"| C
  E --> U["scene, run, replay, tests, tools"]
  D --> U
  C --> U
```

### Other bundles in the same format

An evaluation may use other assets in the same format (`manifest.json`, `library.json`, `library/`, `assets/`,
`parts/`, `crates/`, `robot/`, `assets.json`). Every scene, run, replay and verify call takes the bundle to use; the
default is the pinned one above. A caller names another bundle by its folder or by a pin `{version, sha256, source}`:

```bash
vector-env scene --seed 7 --bundle <folder>
vector-env run --command "..." --scenes 20 --assets-version <V> --assets-sha256 <SHA> --assets-source <source>
vector-env replay --scene scene.json --result result.json --bundle <folder>
vector-env assets pull --version <V> --sha256 <SHA> --source <source>
vector-env assets info --bundle <folder>
```

- A pin is pulled from its own source (`hf://<repo>[@rev]`, a pack folder, or a bundle folder) into
  `VECTOR_ENV_CACHE/<version>~<first 16 hex of sha256>` and reused; a manifest whose sha256 is not the pin's is
  refused. The pinned bundle of `env.yaml` keeps `VECTOR_ENV_CACHE/<version>`.
- A scene records the bundle it came from in `env.assets_version` and `env.assets_sha256`; replay it with the same
  bundle. The scene cache keeps scenes of different bundles in different folders.
- The draw takes its parts from the bundle's library, whatever its size.
- An expert sees the same messages for every bundle. In docker the scene's bundle is mounted at `/bundle`; a
  `--command` expert gets its folder in `VECTOR_SIM_BUNDLE`.
- In Python, `assets.resolve(bundle)` returns the folder of `None` (the pinned bundle), a folder or a pin; pass
  `bundle=` to `scenes.generate`, `scenes.draw_index`, `harness.run`, `harness.arun`, `harness.replay`,
  `harness.trace` and `verifier.verify_result`. One process can use several bundles at once.

## CLI

Run from the vector-env root. With one skill installed `--skill bin-picking` is not needed.

```bash
vector-env scene --seed 7 [--summary] [--draw JSON]
vector-env run --command "node skills/bin-picking/example/solve.mjs" --scenes 20 --seed 1 [--workers 4] [--results FILE]
               [--stderr DIR] [--trace DIR] [--scene-cache DIR | --no-scene-cache]
vector-env run --image ghcr.io/<you>/<repo>@sha256:<digest> --scenes 20 --seed 1 [--pull] [--time-limit 15] [--wall 120]
               [--cpus 4] [--memory 8g] [--docker docker] [--draw JSON]
vector-env replay --scene scene.json --result result.json [--time-limit 15] [--trace FILE]
vector-env assets pull [--version V] [--sha256 SHA] [--source S] [--force] | dir | info [--verify] | manifest --version V | pack --out DIR
```

`scene`, `run`, `replay` and `assets info` also take `--bundle DIR` or `--assets-version V --assets-sha256 SHA
--assets-source S` (see above).

- `run --results FILE` writes one JSON line per scene (outcome, robot time, the rows sent as `ctrl` and `n`, timings,
  `infra`).
- `run --stderr DIR` writes the expert's stderr of every scene to `DIR/<index, 4 digits>-<scene_id>.log`, e.g.
  `0000-s121011998878783-4a5b69a2.log`.
- `run --pull` pulls the image only when it is not on this machine, within the size limits below.
- `run --workers N` runs N scenes at a time and also generates N scenes at a time. Generating a scene (settling the
  parts) takes about 1-2 minutes of one CPU core for a pile scene and dominates short runs, so `run` keeps every generated scene in a cache folder and reuses
  it on the next run with the same seed: `~/.cache/vector-env/scenes/<env version>/<assets sha256>/<draw key>/<config key>/<seed>/<index>.json`
  (also the indexes none of whose draws places a scene). `--scene-cache DIR` or `VECTOR_ENV_SCENE_CACHE=DIR` moves
  it, `--no-scene-cache` or `VECTOR_ENV_SCENE_CACHE=off` turns it off; delete the folder to clear it. The summary
  shows `generate_s`, `scenes_cached` and the `scene_cache` folder. Compare variants of your expert on the same
  `--seed`: they then run on the same scenes, and only the first run generates them.
- `run --trace DIR` replays every scene after the run and writes `DIR/<index, 4 digits>-<scene_id>.json` (below);
  for each failed scene it prints a `why` line.
- `replay` re-simulates a stored result's rows on its scene and prints the outcome; `--trace FILE` also writes the
  scene's trace and prints why it ended.
- `--draw` overrides the random draw (`draw` in `vector_env/skills/bin_picking/env.yaml`) to experiment. The Expert
  round uses the defaults with `expert_draw` over them (`scenes.expert_draw()`): now the arm's joint speed limit,
  `control.max_joint_speed`. `vector-miner eval` draws the same way; here, pass it with `--draw`.
- A draw's `control` (only `max_joint_speed`: rad/s, 6 numbers or one for every joint) goes into the scene's settings
  and over config.yaml's `control` in `meta.config`; the scene's pile is the same with or without it.

### Inspect a failure

```mermaid
flowchart LR
  I["--seed, index"] --> C{"in the scene cache?"}
  C -->|"yes"| S["scene"]
  C -->|"no: --workers at a time"| G["scenes.draw_index"] --> K["cache file"] --> S
  S --> H["harness.run"] --> R["results (--results)"]
  R --> T["--trace: replay tick by tick"] --> F["DIR/index-scene_id.json, why lines"]
```

```bash
.venv/bin/vector-env run --command "node skills/bin-picking/example/solve.mjs" --scenes 30 --seed 1 --workers 4 --results r.jsonl --trace traces
#   why s27260578352828-f7734b96: timed_out at tick 300 (15 s): 15 s | the expert sent 300 rows | the gripper first
#   touched the target (part 1) at tick 51 | ... | the target was held for 18 ticks (ticks 52-69); it was not held
#   from tick 70 | its lowest point got to 202.3 mm below the lift line (the bin rim + 0.05 m) at tick 69

.venv/bin/vector-env scene --seed 27260578352828 > scene.json          # the scene again (its seed is in the scene_id)
.venv/bin/vector-env replay --scene scene.json --result r.jsonl --trace one.json
```

A trace (`format: vector-env-trace/1`) re-simulates the result's rows with the round's rules and records:

| field | what |
|---|---|
| `outcome`, `tick`, `t`, `detail`, `part`, `hash` | the rules' verdict (the same as `replay`) |
| `rows`, `sent`, `held` | rows stepped before the verdict, rows the expert sent, ticks the last row was held after them |
| `reasons` | why it ended, in words: the verdict, the rows, first touch of the target, when the rows close the grip and whether the fingers shut on nothing, when the target was held, how high its lowest point got against the lift line, parts that left the bin. When the harness ended the scene itself (`expert_error`, `wall_timeout`) the first reason says so |
| `summary` | the same as numbers: `target_first_touch`, `target_held` (tick ranges), `other_held`, `grip_first_asked`, `grip_first_shut`, `shut_on_nothing`, `target_max_above_line_mm`, `target_held_above_line_ticks`, `nearest_mm`/`nearest_tick` (tcp to the target's center), `left_bin` |
| `ticks[k]` | per tick (0 = the start): `row` (the 7 values stepped), `q` (arm joints, rad), `grip` (0..1), `shut` (the fingers fully closed), `tcp` (m, world), `tcp_quat` (w, x, y, z), `held` (parts between the two fingers: both pads in older scenes, the pad, follower or spring link of each finger in pile scenes), `touch` (parts touching the gripper), `target` (`pos`, `above_line_mm`, `inside`, `dist_mm`); `after_rows` marks ticks after the expert's last row |
| `lift_line_z`, `hold_s`, `tick_s`, `time_limit_s`, `target`, `result` | the rule constants of the scene, and the run's own result when one was given |

A success needs the target held between the two fingers (both pads in older scenes), its lowest point above `lift_line_z` (the bin rim +
`lift_clear`) and no other part above it, for `hold_s` in a row. `harness.trace(scene, ctrl, n, time_limit_s=15,
result=r)` returns the same in Python.

## Python

The modules are `vector_env.skills.bin_picking.<module>`; the shorter `vector_env.<module>` names are the same
module objects.

```python
from vector_env.skills.bin_picking import scenes, harness, rules, assets   # or: from vector_env import scenes, ...

sc, err = scenes.draw_index(7, 0)       # index 0 of seed 7, retried like the round (None, err when no draw places one)
res = harness.run({"command": ["node", "skills/bin-picking/example/solve.mjs"]}, [sc], time_limit_s=15, wall_s=120)
harness.replay(sc, res[0]["ctrl"], res[0]["n"], time_limit_s=15)
harness.trace(sc, res[0]["ctrl"], res[0]["n"], time_limit_s=15, result=res[0])
```

`scenes.generate(seed)` makes the scene of one exact seed and raises `SceneError` on the seeds whose parts cannot be
placed, and on a pile that holds fewer than 50 or more than 150 parts, does not come to rest, or fills less than
half or more than two thirds of the crate depth (± 0.02); `scenes.draw_index(seed, index)` (and `draw_scene(seed0)`)
try the next seeds as the round does.

### Remote expert

A remote expert (one connection, many scenes in flight) is an object with `send(msg)` and `recv()` (plain or
async) wrapped around, for example, a WebSocket:

```python
class Channel:
    async def send(self, msg: dict) -> None: ...   # raise harness.ChannelClosed when the peer is gone
    async def recv(self) -> dict: ...              # any message of any scene; raise harness.ChannelClosed when
                                                   # the peer is gone, harness.Reconnected when a new connection
                                                   # replaced it (scenes in flight start again)
    def paused(self) -> bool: ...                  # optional: True while the peer is lost and may come back

res = await harness.arun({"remote": Channel()}, scene_list, time_limit_s=15, wall_s=120, workers=8,
                         step_deadline_s=2.0, first_step_deadline_s=10.0, max_restarts=2,
                         restarts_used=None,                                  # restarts per scene so far
                         on_result=cb)                                        # cb(i, r), plain or async
res = harness.run({"remote": Channel()}, scene_list, ...)                      # no event loop running here
res = harness.run({"remote": Channel(), "loop": loop}, scene_list, ...)        # from a thread; loop owns the channel
harness.compare(res, harness.run({"image": ref}, scene_list[:100], time_limit_s=15, wall_s=120))
```

`workers` scenes run at once, each with its own simulator. The harness adds `scene_key` (`"<index>.<restart>"`) to
every message it sends and routes what comes back by it; messages with an unknown key are dropped. The wait for the
first `act` after `start` has the first-step deadline (`harness.remote.first_step_deadline_s`, 10 s, time to plan);
every later wait has the step deadline (`harness.remote.step_deadline_s`, 2 s); the simulator is paused while it
waits, and the wall budget (`wall_s` of the expert's own time per pick) caps both. While the channel's optional
`paused()` (or a `paused` attribute) is true, no deadline and no wall budget runs out: a scene that would time out
waits until the channel is back, then gets a fresh deadline, so a reconnect (`Reconnected`) restarts it and a close
(`ChannelClosed`) ends it `disconnected`, never `step_timeout`. On `Reconnected` every scene in flight starts
again from tick 0 with a new key, at most `max_restarts` times (`harness.remote.max_restarts`, 2); results carry
`scene_key` and `restarts`. `restarts_used` (one number per scene) continues the count of an earlier call: the
scene's first key is `"<index>.<restarts_used[i]>"` and it has only the rest of `max_restarts`. Any other exception
from the channel is `harness_error`.

### Policy service

A policy service (anything that answers `POST <url>/v1/act` with the body below) runs without a wrapper process:

```python
res = harness.run({"policy": {"url": "<policy-url>", "token": tok, "calls": 40, "timeout_s": 60,
                              "episode": "run-1"}}, scene_list, time_limit_s=15, wall_s=120, workers=2)
```

For every call the harness posts this body: `meta` limited to `camera`, `config`, `crate`, `net`, `robot`, `table`
and `tick_s` (no seed, spawns or parts), `qpos` cut to the robot's joints (`meta.robot.arm_joints_qpos` and
`driver_qpos`), `obs`, `target`, the policy's own `state`, `call`, `call_in_try` and `episode`
`"<episode>:<scene_id>"`. It never sends the scene's xml or checkpoint. It steps `ctrl[:max_rows - tick]`, asks for
`obs` again, and after `give_up`, empty `ctrl` or `calls` calls holds the last row until the rules decide. A policy
that does not answer within `timeout_s`, or answers 401, 403, 429 or 5xx, ends the scene `policy_unavailable`
(infra, not the policy's try); a 400, 404, 413 or 422, an answer that is not JSON, or rows that fail `act_error` end
it `expert_error`. The wall budget still applies (`wall_timeout`). Results carry `model`, the last model name the
policy reported. Only this kind can produce `policy_unavailable`: nothing an expert or a remote peer sends maps to it.

### Checks and images

Every act is checked in Python before the simulator sees it (`harness.act_error(msg)`): `rows` must be a list of
rows of 7 numbers (not `true`/`false`), each finite and within ±`harness.remote.max_abs` (100). A channel may also
hand over `{"type":"invalid","scene_key","error"}` for an act it refused itself. A bad act, or any failure while the
simulator applies an act, ends that scene as `expert_error`; only the simulator's `open` and `stop`, or its
process dying (`node.SimCrashed`), are `harness_error`. Python writes JSON to the simulator with `allow_nan=False`,
so a NaN never reaches it.

`harness.compare(results_a, results_b)` pairs the results by `scene_id` (by position when ids are missing or
repeated) and returns `{compared, equal, all_equal, mismatched, infra, only_a, only_b, scenes: [{scene_id, equal,
a, b, outcome_a, outcome_b, infra}]}`. A scene is equal when both action hashes are there and the same; `infra`
counts unequal scenes where a side has an infra outcome (re-run those). `harness.action_hash(rows)` hashes rows the
same way in Python.

### Claims

A result can be handed to someone else as a claim and checked there without running anything:

```python
claim = harness.wire_result(result, limits)          # the upload form (JSON-ready), scores recomputed with limits
errors = harness.check_claim(scene, claim, limits)   # [] = it adds up, else what does not (at most 20 lines)
```

`limits` is `{time_limit_s, picks, max_rows, tick_s, control_hz}` (per pick), optionally `score` (the score
settings, else env.yaml's). A claim has `scene_id`, `outcome`, `success`, `error`, `infra`, `action_hash`,
`rows_sent`, `t`, `tick`, `outs`, `out_parts`, `tcp_path_m`, `joint_path_rad`, `crate_hits`, `target_class`, `score`,
`expert_s`, `wall_s`, and for a pile scene `picks` (each `pick`, `target`, `target_class`, `outcome`, `t`, `tick`,
`outs`, `out_parts`, `tcp_path_m`, `joint_path_rad`, `crate_hits`, `score`, `expert_s`, `action_hash`, `rows_sent`),
`picks_planned`, `successes`. A claim has no `ctrl`, `n`, `act_rows` or `dropped_ctrl`: no action rows. The proof of
the actions is the FNV-1a hash of the rows sent: the scene's `action_hash` and, per pick, `action_hash` and
`rows_sent` (the rows the expert sent while that pick was current, including the rows dropped after its verdict).
`check_claim` checks the scene id, that every hash is 16 lowercase hex digits, the row counts (each pick's
`rows_sent` ≤ `max_rows`, their sum = the scene's `rows_sent`, at most `picks` × `max_rows`), every pick's fields (its
index, a verdict outcome, its ticks within `max_rows` and `t` = ticks × `tick_s`, distinct targets with pick 0 on the
scene's target, the metrics, the pick score), the scene totals, and `score` = `rules.score` of the picks. The last
pick of a scene the harness ended on a fault (`expert_error`, `wall_timeout`, ...) carries that fault as its outcome.
A scene that ends `physics_error` has a `physics_error` pick as its last pick. It cannot see whether the hashes and
outcomes are right: a re-run of the expert decides that. `harness.encode_rows(rows)` and `harness.decode_rows(b64)`
convert rows.

Every result has `expert_s`: the expert's own time, the sum over its acts of the time from the message the harness
sent to the expert's answer (the simulation is not in it; the first act includes the container start). A pile
scene's picks each have their own `expert_s`, and the scene's is their sum. `harness.summary()` adds `expert_s` and
`expert_pick_max_s`.

For images: `harness.run(..., pull=True)` pulls a missing image first; `harness.ensure_image(image)`,
`harness.pull(image)` (always pulls, raising `PullFailed`, `ImageTooLarge` or `DockerUnavailable`, all
`HarnessError` with an `outcome`), `harness.image_size(image)` (bytes on this machine, `None` when absent),
`harness.manifest_size(image)` and `harness.remove_image(image)` (to prune after a round) are there for callers.

## Replay verifier

`vector_env.skills.bin_picking.verifier` (Python, also `vector_env.verifier`) and `js/skills/bin-picking/src/verifier.js`
(`js/skills/bin-picking/bin/verifier.mjs`, the process Python talks to) replay a list of rows on a scene and check
what a log claims. The same check serves a person's log from the console (a phone drives the console) and an
expert's rows: the simulator, rules and hashes are the ones the harness uses.

```python
from vector_env.skills.bin_picking import verifier

r = verifier.verify(scene, rows, time_limit_s=30, claim={"outcome": "success", "tick": 112, "state_hash": "…",
                                                         "marks": [[5, "…"], [10, "…"]]})
r["ok"], r["reason"], r["outcome"], r["tick"], r["t"], r["state_hash"], r["action_hash"], r["divergence"]
verifier.verify_result(scene, result, time_limit_s=15)   # an expert's result: its ctrl, the last row held to the verdict
verifier.probe(scene)                                     # 40 fixed ticks from the checkpoint, a hash every 5: the self-test
verifier.pin()                                            # {sim, code, mujoco, wasm} of the simulator in use
verifier.rows_hash(rows), verifier.chain_seed(nonce, session, scene_id), verifier.chain_next(prev, k, a, b, sh, rows)
```

- `rows`: base64 of float64 rows, raw bytes, or a list of `[q1..q6, grip]`; whole and finite (else `malformed`).
- A person's log (`hold=False`, the default) must end exactly at the rules' verdict: `no_verdict` when it does not
  reach one, `rows_after_verdict` when it goes on. An expert's (`hold=True`) holds its last row until the verdict, as
  the harness does. More rows than `time_limit_s` allows is `over_budget`.
- `claim` (optional): `marks` (`[tick, state hash]` pairs checked as the replay passes them: the first that differs is
  `state_mismatch` with `divergence.tick`), `outcome`, `tick`, `state_hash` (final), `action_hash`, `in_range`
  (`true`: every joint must be within `meta.robot.joint_range` and the grip within 0..1, 1e-9 tolerance, else
  `out_of_range` before the replay; the console's claims set it, an expert's result does not). A scene whose
  checkpoint does not restore to its `state_hash` is `scene_error`.
- `VECTOR_ENV_VERIFIERS` (default 1) Node processes serve the calls (`verifier.workers()`); each keeps
  `VECTOR_ENV_VERIFY_CELLS` (3) compiled scenes.

```mermaid
flowchart LR
  L["rows + claim"] --> V["verifier.verify"]
  S["scene"] --> V
  V --> G{"in_range claimed: rows within the ranges"}
  G -->|"no"| NO
  G -->|"yes"| R["restore checkpoint = state_hash"] --> P["replay with the rules (try_s = time_limit_s)"]
  P --> M{"marks, verdict tick, final hash, action hash = claim"}
  M -->|"yes"| OK["ok: outcome, t, state_hash, action_hash"]
  M -->|"no"| NO["reason, divergence"]
```

## Outcomes

Every result has `outcome` and `infra`. The pick rules give `success`, `missed`, `slipped`, `knocked_out`,
`timed_out`, `wrong_part` (`rules.OUTCOMES`; pile scenes have no `wrong_part` but a `multi_pick` instead:
two or more parts above the lift line at the same tick end the pick as a failure; `rules.PILE_OUTCOMES`; see the
vector-sim README for their rules). The harness adds two groups (`rules.EXPERT_OUTCOMES`,
`rules.INFRA_OUTCOMES`; `INFRA_OUTCOMES` also exported by the JS side):

| outcome | `infra` | meaning |
|---|---|---|
| `expert_error` | no | the expert broke the protocol, gave up, exited, or the container exited after it was created |
| `wall_timeout` | no | the expert's own time (`expert_s`) in one pick reached `wall_s` (the scene: `wall_s` × picks); the simulation does not count |
| `step_timeout` | no | remote: no `act` within the first-step deadline (first act) or the step deadline (later acts) |
| `disconnected` | no | remote: the channel closed, or it reconnected with no restarts left |
| `image_too_large` | no | the image's manifest (compressed) is above `harness.docker.max_image_gb`, or the pulled image is above `max_unpacked_gb` (it is removed again) |
| `docker_unavailable` | yes | no docker binary, or the daemon does not answer |
| `image_missing` | yes | the image is not on this machine and `pull` was not asked for |
| `pull_failed` | yes | the manifest could not be read, or `docker pull` failed or ran past `pull_timeout_s` |
| `start_failed` | yes | the expert command could not be started, or docker never created the container (no `--cidfile` written: daemon error, bad option, image pruned meanwhile) |
| `scene_error` | yes | the scene does not restore to its state hash (not the expert's doing) |
| `harness_error` | yes | the harness itself crashed, or the scene ran past `harness.safety_s` of elapsed time (14400 s, simulation included) |
| `policy_unavailable` | yes | a policy service did not answer (above); a caller also gives it to a command expert's `expert_error` with `exit_code` 75 (an expert that wraps a policy service, when that service is unavailable) |

Every result also has the try metrics `outs` (parts that ended outside the bin), `out_parts`, `tcp_path_m`,
`joint_path_rad`, `crate_hits`, `target_class` (`top`, `blocked`, `buried`, `hidden` in a pile scene, else `null`)
and `score`, the scene score (`rules.score(result, task)`, `null` for an infra outcome):

```
s      = 1 if outcome == success else 0
f_time = 1 - time_weight * min(1, t / time_limit_s)
f_path = 1 - path_weight * min(1, tcp_path_m / path_ref_m)
score  = s * f_time * f_path - out_unit * (2 ** min(outs, 30) - 1)
```

This is the formula of a scene of one try. The settings are env.yaml `score:` (`rules.task(...)["score"]`).
`harness.summary()` adds `counted`, `mean_score` (`rules.total`: the sum of all pick scores over the planned picks of
the counted scenes, a scene of one try being one pick; it can be negative), `picks`, `pick_successes`,
`pick_outcomes`, `success_rate` (successful picks over planned picks), `mean_t_s` and `outs`.

A pile scene is `rules.scene_picks(scene)` picks in the same bin (env.yaml `task.pile.picks`, 10), each with its own
time limit (`task.pile.time_limit_s`, 15 s). Its result has `outcome` `done` (the rules ran the scene to its end)
or the harness outcome that stopped it, `picks` (one entry per pick: `pick`, `target`, `target_class`, `outcome`,
`t`, `tick`, `outs`, `out_parts`, `tcp_path_m`, `joint_path_rad`, `crate_hits`, `score`), the totals
`picks_planned`, `successes`, `outs`, `out_parts`, `tcp_path_m`, `joint_path_rad`, `crate_hits`, and `t`, `tick`,
`n`, `ctrl` over the whole scene. `success` means every planned pick succeeded. Each pick has its own score
(`rules.pick_score`), with `t` the pick's robot time:

```
pick score = -1                                        a part left the bin during the pick (outs > 0), whatever else happened
           = (1 - time_weight * min(1, t / time_limit_s))
             * (1 - path_weight * min(1, tcp_path_m / path_ref_m))
                                                       else, the target was picked
           = 0                                         else
scene score = (sum of its pick scores) / picks_planned
```

With the defaults (time_weight 0.5, path_weight 0) a picked target scores 1.0 at once down to 0.5 at the time limit.
The -1 is `out_unit` (1.0). A planned pick that never ran scores 0. A submission's score is the sum of all pick scores
over all planned picks of its counted scenes (`rules.total`): 100 scenes of 10 picks are 1,000 picks. A pick stopped
by the harness scores 0, or -1 with an out. `physics_error` (the simulation diverged) ends the scene: that pick
scores 0 (-1 with an out), the picks before it count, and the scene counts like any other.

A result whose expert process exited also has `exit_code` (the process's exit code, or the signal name).
`infra: true` results say nothing about the expert: re-run them rather than score them. Only signals the expert
cannot fake decide this (the container's own exit code, 125 included, stays `expert_error`); a container that was
created but failed to start counts as `expert_error`. `harness.summary()` counts them in `infra`. Before an image
runs, `harness.run` checks the daemon (`docker version`) and the image (`docker image inspect`); when either fails
every scene gets the same infra outcome without running.

```mermaid
flowchart TD
  R["harness.run(image)"] --> V{"docker version"}
  V -->|"fails"| DU["docker_unavailable"]
  V --> I{"docker image inspect"}
  I -->|"absent, no pull"| IM["image_missing"]
  I -->|"absent, pull"| M{"manifest size <= max_image_gb"}
  M -->|"no"| TL["image_too_large"]
  M -->|"unreadable / pull fails"| PF["pull_failed"]
  M --> P["docker pull, size <= max_unpacked_gb"]
  P -->|"no: image removed"| TL
  I -->|"present"| S["per scene: docker run --cidfile"]
  P --> S
  S -->|"no cidfile, no protocol line"| SF["start_failed"]
  S -->|"protocol"| O["rules outcome / expert_error / wall_timeout"]
```

## vector-expert/2 and /3

One JSON object per line on the expert's stdin and stdout. Pile scenes use `vector-expert/3` (several picks per
scene, below); every other scene uses `vector-expert/2`.

```
-> {"type":"start","format":"vector-expert/2","scene":{scene_id,xml,meta},"checkpoint","state_hash","target",
    "tick":0,"t":0,"qpos","qvel","obs":{width,height,camera,depth,seg,rgb},"limits":{time_limit_s,control_hz,tick_s,max_rows,max_joint_speed?}}
<- {"type":"act","rows":[[q1..q6,grip],...],"obs":false}
-> {"type":"state","tick","t","qpos","qvel","obs"?}
-> {"type":"end","outcome","t","tick"}
```

- Remote experts get the same messages with a `"scene_key"` field and answer with it (`{"type":"act","scene_key",
  "rows"}`, `{"type":"error","scene_key","error"}`). Scenes ended by the harness (`step_timeout`, `wall_timeout`,
  `expert_error`) still get `{"type":"end","scene_key","outcome","t","tick","error"}`. At most 4 messages of one
  scene may wait unanswered. Row values must be finite JSON numbers within ±100: `NaN`, `Infinity`, `1e999`, strings
  or booleans end the scene as `expert_error`.
- **Determinism is required.** The same scene and the same messages must give the same rows, every run, on any
  machine: seed any randomness from the scene (`scene_id`, `checkpoint`), no clocks, no threads racing on results.
  Runs of one expert are checked against each other with the action hash.
- **Action hash.** Every result has `action_hash` and `rows_sent`: FNV-1a 64-bit (offset basis
  `0xcbf29ce484222325`, prime `0x100000001b3`) over the bytes of every value of every row the expert sent, in the
  order sent, each value as an IEEE-754 float64 in little-endian order with `-0` written as `0`; acts and their
  borders are not hashed, an empty act adds nothing, and rows after the verdict in the last act count. Lowercase
  hex, 16 digits; no rows gives `cbf29ce484222325`. Results the expert never ran for (image or docker problems,
  harness crashes) have `action_hash: null`.
- A row is 6 arm joint targets (rad) and the grip, 0 (open) to 1 (closed); one row per tick of 1/20 s.
- **Joint speed.** In a scene with `control.max_joint_speed` (then also in `limits.max_joint_speed`: rad/s per arm
  joint, now 2.0944, 2.0944, 3.1416, 3.1416, 3.1416, 3.1416 for Expert scenes), each arm target moves at most that
  speed × 0.05 s from the target before it; a farther target is approached at that rate. The grip is not limited.
- **Applied rows.** Every result also has `ctrl_applied`: the rows of `ctrl` as the simulator applied them, each arm
  value clamped to its actuator `ctrlrange` and the grip to 0..1, `-0` as `0`, and in a speed-limited scene each arm
  value moved at most the joint speed × 0.05 s from the row before (from the targets in force at the start:
  `appliedRows(cell, flat, q0)`). `ctrl` and `action_hash` stay the rows
  the expert sent.
- `rows: []` holds the last row until the rules decide. `"obs": true` adds an image to the next state.
- `obs.depth` is uint16 little-endian (units of `camera.depth_unit`); `obs.seg` is uint8 per pixel (0 nothing or the
  table, `i + 1` part i, 254 the crate, 255 the robot), or uint16 little-endian when `obs.seg_dtype` is `"uint16"`
  (pile scenes: 65534 the crate, 65535 the robot). Read `seg_dtype` with a default of `"uint8"`.
- `{"type":"error","error":"..."}` gives up. Anything else on stdout ends the scene as `expert_error`.
- The try ends at the rules' verdict or at `time_limit_s` of robot time (`timed_out`). The wall budget counts only
  the expert's own time (from each message to its answer): `wall_s` per pick, `wall_s` × picks per scene; past it the
  scene ends `wall_timeout`. The elapsed time of a scene, simulation included, is capped by `harness.safety_s`
  (14400 s); past it the scene ends `harness_error`, an infra outcome.
- Every kind (command, docker, remote, policy) holds row values to ±`harness.remote.max_abs` (100); a larger value
  ends the scene `expert_error`.

`vector-expert/3` (pile scenes) is the same, with several picks in one scene:

```
-> {"type":"start","format":"vector-expert/3",...,"target","pick":0,"picks":P,...,"limits":{...}}
-> {"type":"state","pick","tick","t","qpos","qvel","obs"?}
-> {"type":"pick","pick":k,"outcome","t","tick","outs","next":{"pick":k+1,"target"}|null,"qpos","qvel","obs"?}
-> {"type":"end","outcome":"done","t","tick","picks":[{pick,outcome,t,tick,outs}],"successes","outs"}
```

- Each pick is one try on its target with its own `limits.time_limit_s` and `limits.max_rows`; `tick` and `t` in
  `state` and `pick` count within the pick. The robot goes on from where it is: there is no reset between picks.
- After a pick's verdict the rows left in that act are dropped (they still count in the action hash) and the expert
  gets a `pick` message: the pick's outcome, its outs, and the next pick's target with the state and an image. The
  expert answers it with `act` like any state. After the last pick (or when no target is left) `pick` has
  `next: null` and no `obs`, and `end` follows.
- Between picks, a picked target and every part outside the bin are taken away; a part that a pick failed on stays
  and is never a target again.
- The action hash covers every row of the scene, in order. Each pick also has its own `action_hash` and `rows_sent`: the
  rows the expert sent while that pick was current, including the rows dropped after its verdict. The wall budget is `harness.wall_s` of the expert's own time per pick.
- What an expert writes is bounded: a message is at most 1 MiB, at most 4 messages wait unanswered, at most 64 MiB
  in all, and it may leave at most 16 MiB of its input unread. Past any of these the scene ends as `expert_error`
  (`harness.io` in `vector_env/skills/bin_picking/env.yaml`).

### Docker

`docker run --rm -i --pull never --network none --cpus 4 --memory 8g --memory-swap 8g --pids-limit 256 --read-only
--tmpfs /tmp:rw,nosuid,nodev,size=1024m --cap-drop ALL --security-opt no-new-privileges --ipc private --ulimit
nofile=1024:1024 --ulimit core=0 --user 65534:65534 -e HOME=/tmp -v <bundle>:/bundle:ro -e VECTOR_SIM_BUNDLE=/bundle
--cidfile <tmp>/<name>.cid <image>` (`harness.docker` in `vector_env/skills/bin_picking/env.yaml`).

The image must already be there (`--pull`), runs as an unprivileged user and can write only to `/tmp`. Pulls are
capped: `max_image_gb` (10, compressed, read from `docker manifest inspect` before the pull), `max_unpacked_gb`
(30, `docker image inspect` after it) and `pull_timeout_s` (1800); 0 or null turns a cap off. Run the docker daemon
rootless or with `userns-remap`, or set `harness.docker.userns`.

[`example/`](example/README.md) is an almost blind expert (it shows the message loop and never looks at the scene)
with its Dockerfile.

## Tests

From the vector-env root:

```bash
.venv/bin/python -m pytest skills/bin-picking/tests
cd js && node --test skills/bin-picking/test/*.test.js
```

Both find the bundle by the rule above (after `assets pull` nothing else is needed); tests that need it skip with
the reason when there is none.
