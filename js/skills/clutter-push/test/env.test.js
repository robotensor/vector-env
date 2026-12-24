import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { Cells, settle, restore, verifyRows, probeScene, SceneError, simPin } from '../src/env.js';
import { decodeRows, encodeRows } from '@vector/sim/skills/clutter-push/src/index.js';
import { IK } from '@vector/sim/skills/bin-picking/src/ik.js';
import { Teleop } from '@vector/sim/skills/bin-picking/src/teleop.js';

const HERE = path.dirname(fileURLToPath(import.meta.url));
process.env.VECTOR_ENV_DIR ||= path.resolve(HERE, '..', '..', '..', '..');
// the fixture scenes and recorded logs of the clutter-push engine
const { ASSETS, SKIP, SEEDS, scene, log, sceneOf } = await import('@vector/sim/skills/clutter-push/test/helpers.js');
const cells = SKIP ? null : await new Cells(ASSETS, 2).init();

test('settle gives the scene\'s checkpoint and state hash', { skip: SKIP }, () => {
  const sc = scene(SEEDS[0]);
  const s = settle(cells.get(sc));
  assert.equal(s.state_hash, sc.state_hash);
  assert.deepEqual(s.checkpoint, sc.checkpoint);
  assert.deepEqual(s.outside, []);
  assert.equal(s.rested, true);
  assert.equal(s.poses.length, sc.meta.parts.length);
  assert.ok(s.poses.every((p) => p.length === 7));
});

for (const name of ['success', 'lifted', 'pinched', 'dropped', 'disturbed', 'timed_out']) {
  test(`a log is verified to its verdict: ${name}`, { skip: SKIP }, () => {
    const l = log(name), sc = sceneOf(l), cell = cells.get(sc);
    const r = verifyRows(cell, sc, l.rows, { claim: { marks: l.marks, outcome: name, tick: l.tick, state_hash: l.state_hash } });
    assert.equal(r.ok, true, r.detail);
    assert.equal(r.format, 'vector-verify/1');
    assert.equal(r.outcome, name);
    assert.equal(r.success, name === 'success');
    assert.equal(r.tick, l.tick);
    assert.equal(r.checked, l.marks.length);
  });
}

test('a log that goes on after its verdict, or stops before one, is refused', { skip: SKIP }, () => {
  const l = log('pinched'), sc = sceneOf(l), cell = cells.get(sc), rows = decodeRows(l.rows);
  const more = new Float64Array(rows.length + 7);
  more.set(rows);
  more.set(rows.subarray(rows.length - 7), rows.length);
  assert.equal(verifyRows(cell, sc, more).reason, 'rows_after_verdict');
  assert.equal(verifyRows(cell, sc, rows.subarray(0, rows.length - 7)).reason, 'no_verdict');
  const t = log('timed_out'), tsc = sceneOf(t), trows = decodeRows(t.rows);
  const held = verifyRows(cells.get(tsc), tsc, trows.subarray(0, trows.length - 70), { hold: true });
  assert.deepEqual([held.ok, held.outcome, held.tick, held.held], [true, 'timed_out', t.tick, 10]);
});

test('claims that do not hold are found', { skip: SKIP }, () => {
  const l = log('disturbed'), sc = sceneOf(l), cell = cells.get(sc), rows = decodeRows(l.rows);
  assert.equal(verifyRows(cell, sc, l.rows, { claim: { outcome: 'success' } }).reason, 'outcome_mismatch');
  assert.equal(verifyRows(cell, sc, l.rows, { claim: { tick: l.tick + 1 } }).reason, 'tick_mismatch');
  assert.equal(verifyRows(cell, sc, l.rows, { claim: { action_hash: '0000000000000000' } }).reason, 'action_mismatch');
  const bent = Float64Array.from(rows);
  bent[7 * 30] += 0.01;
  const r = verifyRows(cell, sc, encodeRows(bent), { hold: true, claim: { marks: l.marks } });
  assert.equal(r.reason, 'state_mismatch');
  assert.equal(r.divergence.tick, 40);
  assert.equal(verifyRows(cell, sc, 'abc').reason, 'malformed');
  const out = Float64Array.from(rows);
  out[6] = 2;
  assert.equal(verifyRows(cell, sc, out, { claim: { in_range: true } }).reason, 'out_of_range');
  assert.equal(verifyRows(cell, sc, l.rows, { timeLimitS: 2 }).reason, 'over_budget');
  assert.equal(cells.get(sc).cfg.rules.try_s, sc.meta.config.rules.try_s);
});

test('a scene that does not restore to its state hash, or names another target, is a scene error', { skip: SKIP }, () => {
  const sc = scene(SEEDS[0]), cell = cells.get(sc);
  assert.throws(() => restore(cell, { ...sc, state_hash: '0000000000000000' }), SceneError);
  assert.throws(() => restore(cell, { ...sc, target: (sc.target + 1) % sc.meta.parts.length }), SceneError);
  const p = probeScene(cell, sc);
  assert.equal(p.start, sc.state_hash);
  assert.equal(p.marks.length, 8);
});

function ask(script, msgs) {
  return new Promise((resolve, reject) => {
    const p = spawn(process.execPath, [path.join(HERE, '..', 'bin', script)], { env: { ...process.env, VECTOR_ENV_BUNDLE: ASSETS } });
    let out = '';
    p.stdout.on('data', (d) => { out += d; });
    p.on('error', reject);
    p.on('close', () => resolve(out.trim().split('\n').map((x) => JSON.parse(x))));
    p.stdin.end(msgs.map((m) => JSON.stringify(m)).join('\n') + '\n');
  });
}

test('the bins answer line by line', { skip: SKIP }, async () => {
  const sc = scene(SEEDS[0]), l = log('timed_out'), lsc = sceneOf(l);
  const [ping, verify, bad] = await ask('sim.mjs', [{ op: 'ping', id: 1 }, { op: 'verify', scene: sc }, { op: 'nope' }]);
  assert.deepEqual(ping, { id: 1, ok: true });
  assert.deepEqual(verify, { id: null, ok: true, state_hash: sc.state_hash });
  assert.match(bad.error, /unknown op/);
  const [pin, v, se] = await ask('verifier.mjs', [{ op: 'pin' }, { op: 'verify', scene: lsc, rows: l.rows, claim: { outcome: 'timed_out' } },
                                                   { op: 'verify', scene: { ...sc, state_hash: 'x' }, rows: '' }]);
  assert.deepEqual({ ...pin, id: undefined }, { ...simPin(), id: undefined });
  assert.equal(pin.skill, 'clutter-push');
  assert.deepEqual([v.ok, v.outcome, v.tick], [true, 'timed_out', l.tick]);
  assert.deepEqual([se.ok, se.reason], [false, 'scene_error']);
});

test('a console log is checked against the phone samples it was made from', { skip: SKIP }, () => {
  const sc = scene(SEEDS[0]), cell = cells.get(sc);
  const S = new Map();
  for (let i = 0; i < 90; i++) {
    S.set(i, { type: 'input', n: i, s: i + 1, t: i / 30, src: 'native_ar', tr: 'normal', cf: 1, c: i >= 2, g: 1, pr: false, sn: 1,
               p: [0.002 * i, 0, -0.002 * i], q: [0, 0, 0, 1] });
  }
  const ep = restore(cell, sc);
  ep.beginTry(sc.target);
  const ik = new IK(cell), t = new Teleop(cell, ik), rows = [], recs = [];
  t.begin();
  for (let k = 0; k < 50; k++) {
    const n = Math.floor(1.5 * k), row = t.tick({ n, flags: 0, az: -1, sens: 1 }, S.get(n)).row;
    rows.push(...row);
    recs.push(n, 0, -1, 1);
    if (ep.stepTry(row)) break;
  }
  ik.dispose();
  const teleop = { ticks: Buffer.from(Float64Array.from(recs).buffer).toString('base64'), samples: [...S] };
  const flat = Float64Array.from(rows);
  const ok = verifyRows(cell, sc, flat, { hold: true, teleop });
  assert.equal(ok.ok, true, ok.detail);
  assert.deepEqual(ok, verifyRows(cell, sc, flat, { hold: true }));
  const bad = flat.slice();
  bad[7 * 12 + 6] = 0.2;
  const r = verifyRows(cell, sc, bad, { hold: true, teleop });
  assert.deepEqual([r.ok, r.reason, r.teleop_tick], [false, 'not_driven', 12]);
});
