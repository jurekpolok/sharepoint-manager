// Run with `npm test` (Node's own test runner, no extra packages).

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { actionResults } from './results.js';

const listed = new Map([['b!d/01A', { id: 'b!d/01A', name: 'old.mov', size: 5_000_000_000 }]]);

test('a file still in the lists keeps its name and size', () => {
  const [row] = actionResults([{ id: 'b!d/01A', ok: false, reason: 'The file changed since the last scan.', size: 1 }], listed);
  assert.deepEqual(row, { f: listed.get('b!d/01A'), ok: false, reason: 'The file changed since the last scan.' });
});

test('a moved file that already left the lists counts with the size the backend sent', () => {
  const rows = actionResults([{ id: 'b!d/01B', ok: true, size: 2_147_483_648 }, { id: 'b!d/01C', ok: true, size: '1024' }], listed);
  assert.deepEqual(rows.map((r) => r.f.size), [2_147_483_648, 1024]);
  assert.deepEqual(rows.map((r) => [r.f.id, r.f.name, r.ok, r.reason]), [['b!d/01B', 'A file', true, undefined], ['b!d/01C', 'A file', true, undefined]]);
});

test('without a size the file counts as nothing, never as not-a-number', () => {
  const rows = actionResults([{ id: 'b!d/01D', ok: true }, { id: 'b!d/01E', ok: true, size: null }, { id: 'b!d/01F', ok: true, size: 'x' }], listed);
  assert.deepEqual(rows.map((r) => r.f.size), [0, 0, 0]);
});
