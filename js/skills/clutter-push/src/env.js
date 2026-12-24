import { createHash } from 'node:crypto';
import readline from 'node:readline';
import { mujoco, bundleFiles, simPin } from '@vector/sim/skills/clutter-push/src/node.js';
import { findBundle, MISSING } from '@vector/sim/skills/clutter-push/src/bundle.js';
import { Cell, Episode, CTRL, replayRows, rowsHash, flatRows, b64ToF64, probe as simProbe } from '@vector/sim/skills/clutter-push/src/index.js';
import { IK } from '@vector/sim/skills/bin-picking/src/ik.js';
import { teleopRows } from '@vector/sim/skills/bin-picking/src/teleop.js';

export const VERIFY_FORMAT = 'vector-verify/1';

export class SceneError extends Error {}

export function bundleDir() {
  const b = process.env.VECTOR_ENV_BUNDLE || process.env.VECTOR_SIM_BUNDLE || findBundle();
  if (!b) throw new Error(MISSING);
  return b;
}

/** JSON lines on stdin, one answer line each on stdout. */
export async function lines(handle) {
  const out = (o) => process.stdout.write(JSON.stringify(o) + '\n');
  for await (const line of readline.createInterface({ input: process.stdin, crlfDelay: Infinity })) {
    if (!line.trim()) continue;
    let msg;
    try {
      msg = JSON.parse(line);
    } catch {
      out({ error: 'not JSON' });
      continue;
    }
    try {
      out(await handle(msg));
    } catch (e) {
      out({ id: msg.id ?? null, error: String(e.message || e), kind: e.name });
    }
  }
}

/** Compiled cells by scene (xml + meta), the `keep` most recent ones. */
export class Cells {
  constructor(bundle, keep = 2) {
    this.bundle = bundle;
    this.keep = keep;
    this.cache = new Map();
    this.mj = null;
  }

  async init() { this.mj = await mujoco(); return this; }

  get(scene) {
    const key = cellKey(scene);
    let cell = this.cache.get(key);
    if (cell) {
      this.cache.delete(key);
      this.cache.set(key, cell);
      cell.cfg.rules.try_s = cell.tryS0;
      return cell;
    }
    cell = Cell.create(this.mj, bundleFiles(this.bundle, scene).files, { scene_id: scene.scene_id, xml: scene.xml, meta: scene.meta });
    cell.tryS0 = cell.cfg.rules.try_s;
    this.cache.set(key, cell);
    while (this.cache.size > this.keep) {
      const [k, old] = this.cache.entries().next().value;
      this.cache.delete(k);
      old.dispose();
    }
    return cell;
  }
}

export function cellKey(scene) {
  const h = createHash('sha256');
  h.update(String(scene.xml));
  h.update('\0');
  h.update(JSON.stringify(scene.meta ?? null));
  return h.digest('hex');
}

export function setLimit(cell, timeLimitS) {
  if (timeLimitS !== undefined && timeLimitS !== null) {
    if (!(Number.isFinite(timeLimitS) && timeLimitS > 0)) throw new SceneError('time_limit_s must be a positive number');
    cell.cfg.rules.try_s = timeLimitS;
  }
  return cell.cfg.rules.try_s;
}

/** The fill of a new scene: the checkpoint, its state hash, the parts that ended off the table (`outside`), whether
 * the parts came to rest before settle_max_ticks, and every part's pose [x, y, z, qw, qx, qy, qz]. */
export function settle(cell) {
  const ep = new Episode(cell);
  ep.beginFill();
  while (!ep.fillStep());
  ep.sealSetup();
  const P = cell.meta.parts, d = cell.d;
  return { checkpoint: ep.checkpoint(), state_hash: cell.hash(), outside: ep.fill.outside, ticks: ep.fill.k,
           rested: ep.fill.rest >= ep.fill.F.rest_ticks,
           poses: P.map((p) => Array.from(d.qpos.subarray(p.qpos, p.qpos + 7))) };
}

export function restore(cell, scene) {
  if (!scene.checkpoint) throw new SceneError('the scene has no checkpoint');
  if (typeof scene.state_hash !== 'string' || !scene.state_hash) throw new SceneError('the scene has no state hash');
  let ep;
  try {
    ep = Episode.restoreCheckpoint(cell, scene.checkpoint);
  } catch (e) {
    throw new SceneError(`checkpoint does not fit the scene: ${e.message}`);
  }
  const hash = cell.hash();
  if (hash !== scene.state_hash) throw new SceneError(`state hash ${hash} is not the scene's ${scene.state_hash}`);
  const t = scene.target;
  if (!(Number.isInteger(t) && t >= 0 && t < cell.n) || !cell.active[t]) throw new SceneError('the target is not a part of the scene');
  if (!cell.push || cell.push.target !== t) throw new SceneError('the target is not the scene\'s push target');
  return ep;
}

export function rowRanges(cell) {
  return [...cell.R.joint_range.map(([lo, hi]) => [lo, hi]), [0, 1]];
}

export function outOfRange(cell, flat, eps = 1e-9) {
  const lim = rowRanges(cell);
  for (let k = 0; k < flat.length; k++) {
    const [lo, hi] = lim[k % CTRL];
    if (!(flat[k] >= lo - eps && flat[k] <= hi + eps)) return { tick: Math.floor(k / CTRL), col: k % CTRL, value: flat[k] };
  }
  return null;
}

const markMap = (marks) => {
  const m = new Map();
  for (const x of marks || []) {
    if (!Array.isArray(x) || x.length !== 2 || !Number.isInteger(x[0]) || typeof x[1] !== 'string') throw new Error('marks are [tick, hash] pairs');
    m.set(x[0], x[1]);
  }
  return m;
};

/** Replays a log of rows on a scene and checks what it claims (`claim`: marks, action_hash, outcome, tick,
 * state_hash; `in_range`: every value inside its row range). `hold` keeps the last row until the verdict. */
// The phone made the rows (`teleop`: { ticks: base64 float64 tick records, samples: [[n, sample], ...] }), from the
// scene's start: the bin-picking engine's teleopRows on an IK of its own.
export function teleopCheck(cell, scene, flat, teleop) {
  let ticks, samples;
  try {
    ticks = b64ToF64(String(teleop.ticks ?? ''));
    samples = new Map((teleop.samples || []).map(([n, s]) => [n, s]));
  } catch (e) {
    return { ok: false, tick: 0, reason: 'malformed', detail: `teleop: ${e.message}` };
  }
  restore(cell, scene);
  const ik = new IK(cell);
  try { return teleopRows(cell, ik, flat, ticks, samples, { ctrl: CTRL }); } finally { ik.dispose(); }
}

export function verifyRows(cell, scene, rows, { timeLimitS = null, hold = false, claim = null, every = 1, withMarks = false,
                                               teleop = null } = {}) {
  const lim = setLimit(cell, timeLimitS);
  const budget = Math.ceil(lim / cell.meta.tick_s - 1e-9);
  restore(cell, scene);
  let flat;
  try { flat = flatRows(rows); } catch (e) { return refuse('malformed', e.message); }
  const n = flat.length / CTRL;
  if (n > budget) return refuse('over_budget', `the log has ${n} rows, the budget is ${budget} ticks (${lim} s)`);
  if (claim && claim.in_range) {
    const x = outOfRange(cell, flat);
    if (x) return refuse('out_of_range', `row ${x.tick} column ${x.col + 1} is outside the actuator range`);
  }
  if (teleop) {
    const t = teleopCheck(cell, scene, flat, teleop);
    if (!t.ok) return { ...refuse(t.reason, t.detail), teleop_tick: t.tick };
    restore(cell, scene);
  }
  const action_hash = rowsHash(flat);
  const r = replayRows(cell, { checkpoint: scene.checkpoint, target: scene.target }, flat, { every, hold });
  const out = { format: VERIFY_FORMAT, ok: true, reason: null, detail: null, outcome: r.outcome, success: r.outcome === 'success',
                part: r.part, tick: r.tick, t: r.t, rows: n, used: r.rows, extra: r.extra, held: r.held, budget,
                state_hash: r.hash, action_hash, divergence: null, checked: 0, tcp_path_m: r.tcp_path_m,
                joint_path_rad: r.joint_path_rad, table_hits: r.table_hits, max_move_m: r.max_move_m,
                max_lift_m: r.max_lift_m, goal_dist_m: r.goal_dist_m, goal_yaw_rad: r.goal_yaw_rad };
  if (withMarks) out.marks = r.marks;
  const bad = (reason, detail) => Object.assign(out, { ok: false, reason, detail });
  if (!hold && r.outcome === null) bad('no_verdict', `the rules gave no verdict within the ${n} rows of the log`);
  if (!hold && r.extra > 0) bad('rows_after_verdict', `the verdict came at tick ${r.tick}, the log goes on to ${n}`);
  if (!claim) return out;
  let want;
  try { want = markMap(claim.marks); } catch (e) { return bad('malformed', e.message); }
  for (const [tick, hash] of r.marks) {
    if (!want.has(tick)) continue;
    out.checked++;
    if (want.get(tick) !== hash) {
      out.divergence = { tick, want: want.get(tick), got: hash };
      return bad('state_mismatch', `the state differs from tick ${tick} on`);
    }
  }
  if (claim.action_hash && claim.action_hash !== action_hash) return bad('action_mismatch', 'the rows are not the ones hashed');
  if (claim.outcome !== undefined && claim.outcome !== r.outcome) return bad('outcome_mismatch', `the replay gives ${r.outcome}, the log claims ${claim.outcome}`);
  if (claim.tick !== undefined && claim.tick !== r.tick) return bad('tick_mismatch', `the replay ends at tick ${r.tick}, the log claims ${claim.tick}`);
  if (claim.state_hash && claim.state_hash !== r.hash) return bad('state_mismatch', 'the final state differs');
  return out;
}

function refuse(reason, detail) {
  return { format: VERIFY_FORMAT, ok: false, reason, detail, outcome: null, success: false, part: null, tick: 0, t: 0, rows: 0,
           used: 0, extra: 0, held: 0, budget: null, state_hash: null, action_hash: null, divergence: null, checked: 0 };
}

export function probeScene(cell, scene, { ticks = 40, every = 5 } = {}) {
  restore(cell, scene);
  return simProbe(cell, scene.checkpoint, { ticks, every });
}

export { simPin };
