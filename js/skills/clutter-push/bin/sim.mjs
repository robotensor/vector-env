#!/usr/bin/env node
import { Cells, settle, restore, lines, bundleDir } from '../src/env.js';

const cells = await new Cells(bundleDir()).init();

await lines(async (m) => {
  const id = m.id ?? null, sc = m.scene;
  if (m.op === 'ping') return { id, ok: true };
  if (m.op === 'settle') return { id, ...settle(cells.get(sc)) };
  if (m.op === 'verify') {
    const cell = cells.get(sc);
    try {
      restore(cell, sc);
      return { id, ok: true, state_hash: cell.hash() };
    } catch (e) {
      return { id, ok: false, reason: String(e.message || e) };
    }
  }
  throw new Error(`unknown op ${JSON.stringify(m.op)}`);
});
