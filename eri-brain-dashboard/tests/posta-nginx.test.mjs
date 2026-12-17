// SPDX-License-Identifier: MPL-2.0
// ERI Mail and nginx (SPEC §941): EVERY path the Posta client can ask must pass one of the allowlist locations of nginx.conf. The generic
// allowlist test only needs ONE sample path of a file to match, so it cannot see a pattern that is too narrow for one route (an agent id
// longer than the pattern allows, a job id of another length): this one checks each path the client builds, one by one.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { createClient } from '../js/mail/client.js';

const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
const locs = [...conf.matchAll(/location ~ "(\^\/assist\/v1\/[^"]*)" \{/g)].map(m => new RegExp(m[1]));

/** Every path the client can build, with ids shaped like the ones the server really makes. */
async function clientPaths() {
  const seen = [];
  const c = createClient({ transport: async (path, o) => { seen.push(`${o.method || 'GET'} ${path.split('?')[0]}`); return {}; } });
  const MB = 'work-imap', GM = 'gmail-a1b2c3', JOB = 'j0123456789abcdef', UNDO = 'u0123456789abcdef', EXP = 'x0123456789abcdef', RULE = 'r0123456789ab', DRAFT = 'd0123456789ab';
  const ENTRY = 'a'.repeat(24);
  await c.mailboxes(); await c.providers(); await c.discover('a@example.test');
  for (const id of [MB, GM]) {
    await c.folders(id); await c.messages(id, {}); await c.usage(id); await c.sync(id); await c.changes(id, 1);
    await c.thread(id, 'th~x'); await c.thread(id, '18c0ffee');
    for (const m of ['g:18c0ffee', 'i:0a1b2c3d.7.42']) { await c.message(id, m); await c.source(id, m); }
    await c.settings(id, {}); await c.estimate(id); await c.backfill(id, {}); await c.latestJob(id); await c.job(id, JOB); await c.jobLimits(id, JOB, {});
    for (const a of ['start', 'pause', 'resume', 'cancel', 'retry']) await c.jobAction(id, JOB, a);
    await c.exportCopy(id, 'mbox'); await c.deleteData(id, 'x'); await c.actions(id, [], 'k'); await c.undo(id, UNDO); await c.compose(id, {}); await c.assist(id, {});
    await c.rules(id); await c.saveRule(id, {}); await c.saveRule(id, {}, RULE); await c.deleteRule(id, RULE); await c.orderRules(id, []); await c.exportRules(id); await c.importRules(id, {});
    for (const a of ['enable', 'disable', 'preview', 'apply']) await c.ruleAction(id, RULE, a);
    for (const d of ['sieve', 'gmail']) await c.compileRule(id, RULE, d);
  }
  // the three kinds of agent id the server makes: a profile id, the assistant's account, an agent
  await c.agents();
  for (const aid of ['profile:support', 'profile:a_b-c', 'assistant:assistant', 'assistant:eri-inbox', 'intake:assistant', 'agent:ag_0123abcd']) { await c.agentTimeline(aid, {}); await c.agentEntry(aid, ENTRY); }
  await c.draftAction(DRAFT, 'approve'); await c.draftAction(DRAFT, 'reject');
  return [...new Set(seen)];
}

test('every path of the Posta client passes an allowlist location of nginx.conf', async () => {
  assert.ok(locs.length >= 3);
  const paths = await clientPaths();
  assert.ok(paths.length > 60, `only ${paths.length} paths: the walk is broken`);
  const blocked = paths.filter(p => !locs.some(re => re.test('/assist' + p.replace(/^[A-Z]+ /, '').replace(/%3A/gi, ':').replace(/%7E/gi, '~'))));
  assert.deepEqual(blocked, [], 'blocked by nginx.conf (404):\n' + blocked.join('\n'));
});

test('the mail locations keep the guards and the headers of the first one, and stay allowlists', () => {
  const blocks = [...conf.matchAll(/location ~ "\^\/assist\/v1\/(?:\(mail\/|mail\/\()[^"]*" \{[\s\S]*?\n    \}/g)].map(m => m[0]);
  assert.ok(blocks.length >= 2, 'the two mail locations');
  for (const b of blocks) {
    for (const needle of ['if ($assist_cross_origin) { return 403; }', 'if ($imp_active) { return 403; }', 'proxy_set_header Authorization "";', 'proxy_set_header X-Admin-Token "";',
      'proxy_set_header X-Brain-Proxy-Secret', 'add_header Cache-Control "no-store" always;']) assert.ok(b.includes(needle), needle);
  }
  const no = ['/assist/v1/mail/agents/profile:x/timeline/x', '/assist/v1/mail/agents/PROFILE:x/timeline', '/assist/v1/mail/agents/profile:x/entries/zz', '/assist/v1/mail/agents/profile:x/entries/' + 'a'.repeat(23),
    '/assist/v1/mail/mailboxes/work-imap/jobs/x', '/assist/v1/mail/mailboxes/work-imap/rules/r1/compile/shell', '/assist/v1/mail/mailboxes/work-imap/actions/u1/redo', '/assist/v1/mail/mailboxes/work-imap/send',
    '/assist/v1/mail/mailboxes/../x', '/assist/v1/mail/agents/../x'];
  for (const p of no) assert.ok(!locs.some(re => re.test(p)), p);
});
