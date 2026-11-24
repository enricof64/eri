// SPEC §253: the mirrored CLI sessions in the dashboard (js/chat/code-cli.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isCli, cliMeta, cliBadge, transcriptHtml } from '../js/chat/code-cli.js';
import { queriSvg } from '../js/chat/queri.js';

const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const t = (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k);

test('a row is a CLI row only by origin', () => {
  assert.equal(isCli({ origin: 'cli' }), true);
  assert.equal(isCli({ id: 'abc' }), false);
  assert.equal(isCli(null), false);
});

test('the meta line names the folder and the machine', () => {
  assert.match(cliMeta({ path: '~/proj', machine: 'mac' }, t, '5 min'), /~\/proj.*mac.*5 min/);
});

test('a transcript with hostile text comes out escaped, never as markup', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const html = transcriptHtml([
    { kind: 'message', body: { role: 'user', text: evil } },
    { kind: 'tool_call', body: { tool: evil, args: { command: evil } } },
    { kind: 'tool_result', body: { tool: 'bash', ok: false, text: `</pre><script>alert(1)</script>${evil}` } },
    { kind: 'model', body: { model: evil } },
  ], t, esc);
  assert.ok(!/<img|<script/i.test(html));
  assert.match(html, /&lt;img/);
});

test('an empty transcript says so', () => {
  assert.match(transcriptHtml([], t, esc), /tab\.chat\.code\.cli\.empty/);
});

test('the badge is the one QuERI, labelled and titled «ERI CLI · machine», the machine escaped', () => {
  const html = cliBadge({ machine: 'mac' }, t, esc, queriSvg());
  assert.match(html, /class="code-cli-badge"/);
  assert.match(html, /aria-label="tab\.chat\.code\.cli\.badge:\{&quot;machine&quot;:&quot;mac&quot;\}"/);
  assert.ok(html.includes(queriSvg()), 'the dashboard\'s QuERI, not a copy');
  assert.match(cliBadge({}, t, esc, '<svg/>'), /title="tab\.chat\.code\.cli\.badge_nomachine"/);
  const evil = cliBadge({ machine: '"><img src=x onerror=alert(1)>' }, t, esc, '<svg/>');
  assert.ok(!/<img/i.test(evil));
});
