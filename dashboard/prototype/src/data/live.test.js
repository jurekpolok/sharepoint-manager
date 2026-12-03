// Run with `npm test` (Node's own test runner, no extra packages).

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { hostOf, pathOf } from './live.js';

test('a file link gives its decoded path', () => {
  assert.equal(pathOf('https://contoso.sharepoint.com/sites/a/Shared%20Documents/Q3%20plan.docx'), '/sites/a/Shared Documents/Q3 plan.docx');
});

test('a link that cannot be read is shown as it is, and the page still loads', () => {
  assert.equal(pathOf('https://contoso.sharepoint.com/sites/a/100%.docx'), 'https://contoso.sharepoint.com/sites/a/100%.docx');
  assert.equal(pathOf('not a link'), 'not a link');
});

test('the tenant host comes from a site link, or is empty', () => {
  assert.equal(hostOf('https://contoso.sharepoint.com/sites/a'), 'contoso.sharepoint.com');
  assert.equal(hostOf('not a link'), '');
  assert.equal(hostOf(undefined), '');
});
