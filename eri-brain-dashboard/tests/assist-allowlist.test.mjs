// SPDX-License-Identifier: MPL-2.0
// SPEC §169: every brain-assist path the dashboard calls must pass nginx's
// `/assist/v1/` allowlist — and must be a real brain-assist route.
//
// Why a static test: the allowlist is one regex in nginx.conf and the calls are
// spread over ~30 modules. Twelve paths (news, integrations, spaces, chat prefs,
// documents, approvals, timers, browser…) answered 404 at nginx in production
// because nobody added them to the regex: the feature worked against
// brain-assist in its own tests and failed only behind the dashboard.
//
// What it reads, without running the code:
//   - every '/v1/…' and '/assist/v1/…' string or template literal in js/;
//   - which side it goes to: `assist(` (or a wrapper ending in `assist`) and a
//     `/assist/` prefix mean brain-assist, `api(` / `mem(` mean eri-brain-api; a
//     literal built elsewhere and called later must be listed in INDIRECT below
//     (unlisted ones fail the test: that is where the bug hid);
//   - `${…}` segments become representative ids (ws_…, pr_…, hex…) and a path
//     passes when one of them matches, the query string dropped.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';

const DASH = new URL('..', import.meta.url).pathname;
const REPO = new URL('../..', import.meta.url).pathname;

function walk(dir, ext, out = []) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name);
    if (e.isDirectory()) { if (e.name !== 'tests' && e.name !== '__pycache__') walk(p, ext, out); } else if (p.endsWith(ext)) out.push(p);
  }
  return out;
}

// ── nginx ───────────────────────────────────────────────────────────────────
export function allowRegex() {
  const conf = readFileSync(join(DASH, 'nginx.conf'), 'utf8');
  // nginx refuses a single parameter longer than 4096 bytes, so the allowlist may be split over several
  // `location ~ "^/assist/v1/(…)$"` blocks: a path is allowed when ANY of them matches.
  const locs = [...conf.matchAll(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/g)];
  assert.ok(locs.length, 'the /assist/v1/ allowlist location is missing from nginx.conf');
  for (const l of locs) assert.ok(l[0].length < 4000, 'an /assist/v1/ allowlist location is close to nginx\'s 4096-byte parameter limit: split it');
  // the map routes (self-hosted tiles, the basemap) have locations of their own: the allowlist line is near nginx's size limit
  const own = [...conf.matchAll(/location ~ "(\^\/assist\/v1\/map\/[^"]*)" \{/g)].map(m => m[1]);
  return new RegExp(['^/assist/v1/(' + locs.map(l => l[1]).join('|') + ')$', ...own].join('|'));
}

// ── brain-assist routes (APIRouter prefixes + decorators) ───────────────────
function assistRoutes() {
  const routes = [];
  for (const f of walk(join(REPO, 'brain-assist', 'assist'), '.py')) {
    const src = readFileSync(f, 'utf8');
    const prefixes = { app: '' };
    for (const m of src.matchAll(/^(\w+)\s*=\s*APIRouter\(([^)]*)\)/gm)) {
      const p = m[2].match(/prefix\s*=\s*["']([^"']*)["']/);
      prefixes[m[1]] = p ? p[1] : '';
    }
    for (const m of src.matchAll(/@(\w+)\.(?:get|post|put|patch|delete|websocket|api_route)\(\s*["']([^"']*)["']/g)) {
      if (!(m[1] in prefixes)) continue;
      const path = prefixes[m[1]] + m[2];
      const re = path.replace(/[.+^$()|[\]\\]/g, '\\$&')
        .replace(/\{[A-Za-z_]\w*:path\}/g, '.+').replace(/\{[A-Za-z_]\w*\}/g, '[^/]+');
      routes.push(new RegExp('^' + re + '/?$'));
    }
  }
  return routes;
}

// ── dashboard literals ──────────────────────────────────────────────────────
const U = '01J0000000000000000000000Z'; // 26 Crockford chars, as the ULIDs
const IDS = {
  spaces: ['ws_' + U, 'personal:ellis'], projects: ['pr_' + U], tickets: ['tk_' + U, 'ERI-12'],
  attachments: ['ta_' + U, '0'],   // ta_: a ticket's attachment; 0: the position of an e-mail card's attachment (SPEC §865)
  sessions: ['0123456789abcdef0123456789abcdef', '0123456789abcdef'],
  connections: ['0123456789abcdef'], 'eval-cases': ['ev_0123456789abcdef0123'], artifacts: ['art_0123abcd'],
  timers: ['tmr_0123456789ab'], new: ['np_0123456789abcdef01234567'],
  cards: ['mc_0123456789abcdef0123456789abcdef'],     // SPEC §263: the email composer card
  'secret-cards': ['sc_0123456789abcdef0123456789abcdef'],   // SPEC §838: the secure setup card
  contacts: ['42'], notes: ['42'], facts: ['0123456789ab'],   // SPEC §190.4: the contact fact cards
  drafts: ['0123abcd'],                               // SPEC §863: the share card's draft (8 hex)
  candidates: ['0123456789abcdef'],                   // roadmap C2 ingest: an address to confirm (16 hex)
  proposals: ['0123456789abcdef'],                    // roadmap C3: a proposal about a person (16 hex)
  video: ['vc_0123456789abcdef0123'], lobby: ['w_0123456789abcdef'],   // video calls: the call id, the waiting guest
  devices: ['0123456789abcdef', 'dsk_0123456789ab'],  // a phone's settings entry; an ERI Desktop device (dsk_ + 12 hex)
  machines: ['m_0123456789abcdef0123'],               // SPEC §580: a machine of the eri CLI remote control
};
const GENERIC = ['ws_' + U, 'pr_' + U, 'tk_' + U, 'ta_' + U, '0123456789abcdef', '0123456789abcdef0123456789abcdef',
  'my-skill', 'agent', 'skill', 'cancel', 'ERI-12', '42', 'abc'];

/** Template literal -> parts: strings and `${…}` placeholders (brace-aware). */
function parts(tpl) {
  const out = []; let s = ''; let i = 0;
  while (i < tpl.length) {
    if (tpl[i] === '$' && tpl[i + 1] === '{') {
      let depth = 1; let j = i + 2;
      while (j < tpl.length && depth) { if (tpl[j] === '{') depth++; else if (tpl[j] === '}') depth--; j++; }
      out.push(s, null); s = ''; i = j;
    } else s += tpl[i++];
  }
  out.push(s);
  return out;
}

/** `'/v1/x/' + id + '/accept'` -> the `${…}` template of the whole chain. */
function concatTail(src, pos) {
  let out = ''; let i = pos;
  for (;;) {
    const plus = src.slice(i).match(/^\s*\+\s*/);
    if (!plus) return out;
    i += plus[0].length;
    const q = src[i];
    if (q === "'" || q === '"') {
      const end = src.indexOf(q, i + 1);
      out += src.slice(i + 1, end); i = end + 1;
    } else {
      let depth = 0; const start = i;
      while (i < src.length) {
        const c = src[i];
        if ('([{'.includes(c)) depth++;
        else if (')]}'.includes(c)) { if (!depth) break; depth--; } else if (!depth && '+,;?:'.includes(c)) break;
        else if (!depth && c === '\n') break;
        i++;
      }
      if (i === start) return out;
      out += '${x}';
    }
  }
}

/** Every concrete path a template stands for (placeholders -> ids). */
function expand(lit) {
  const ps = parts(lit);
  let acc = [''];
  for (const p of ps) {
    if (p === null) {
      acc = acc.flatMap(a => {
        const head = a.split('?')[0];
        if (a.includes('?')) return [a]; // a query value: dropped below anyway
        if (!head.endsWith('/')) return ['', ...GENERIC.map(g => '/' + g)].map(id => a + id);
        const seg = head.slice(0, -1).slice(head.slice(0, -1).lastIndexOf('/') + 1);
        return (IDS[seg] || GENERIC).map(id => a + id);
      });
    } else acc = acc.map(a => a + p);
    if (acc.length > 20000) acc = acc.slice(0, 20000);
  }
  // `{z}/{x}/{y}` in a tile URL template stand for any tile numbers
  return [...new Set(acc.map(a => a.split('?')[0].split('#')[0].replace(/^\/assist/, '').replace(/\{z\}/g, '3').replace(/\{x\}/g, '4').replace(/\{y\}/g, '5')))];
}

// Literals not passed straight to assist()/api(): built in one module, called
// in another. Key: file → [literal prefix, side]. A new indirect literal must
// be added here, on purpose (side 'assist' or 'mem0'; 'skip' = documentation).
const INDIRECT = {
  'js/settings/search-gateway.js': [['/v1/app/search/gateway', 'assist']],   // ERI Search settings: administrator, proxied by brain-assist
  'js/finance/client.js': [['/v1/app/approvals/', 'assist'], ['/v1/finance/portfolio/source', 'assist']],      // SPEC §919: the approval the Data tab waits for
  'js/wiki/host.js': [['/v1/wiki/', 'assist']],        // SPEC §806: the native wiki, proxied by brain-assist
  'js/tabs/mail-connect.js': [['/v1/users/', 'mem0']],
  'js/calendar/source.js': [['/v1/pim', 'mem0'], ['/v1/tasks/', 'mem0'], ['/v1/crm/', 'mem0']],   // the invitation inbox, the tasks pane, the people to link
  'js/people/import.js': [['/v1/crm/', 'mem0']],   // the vCard import: a preview, then the confirmed write (the person's own address book)
  'js/people/tools.js': [['/v1/crm/', 'mem0']],   // the whole-address-book export (a download of the person's own contacts)
  'js/people/source.js': [['/v1/pim', 'mem0'], ['/v1/people/', 'mem0']],   // the PIM pass-through and the photo routes of eri-brain-api
  'js/people/note-review.js': [['/v1/pim', 'mem0']],   // a person's review of imported notes: the pass-through, person-only at the service
  'js/people/duplicates-ui.js': [['/v1/people/', 'mem0']],   // «Delete this contact» on a test card: the person's own forget route (signed-in person only)
  'js/second-factor.js': [['/v1/auth/2fa', 'mem0']],       // the ERI-held second factor, eri-brain-api
  'js/chat/artifacts.js': [['/v1/artifacts/', 'samples']],
  'js/chat/artifact-share-model.js': [['/v1/artifact-share/', 'assist'], ['/v1/artifacts/', 'assist']],   // «Condividi con link»: config, list, create, revoke
  'js/chat/automation.js': [['/v1/schedules', 'skip']],
  'js/chat/browser.js': [['/v1/browser/', 'assist']],
  'js/chat/citations.js': [['/v1/app/document', 'skip']], // a prefix check on a server-sent URL
  'js/chat/code-files.js': [['/v1/code/', 'samples']],
  'js/chat/code.js': [['/v1/code/sessions/', 'assist']],
  'js/chat/feedback.js': [['/v1/history/', 'assist']],
  'js/chat/project-folders-ui.js': [['/v1/history/', 'assist']],
  'js/chat/project-folders.js': [['/v1/history/', 'samples']],
  'js/chat/shared-folders.js': [['/v1/history/', 'samples']],
  'js/chat/self-review.js': [['/v1/self-review', 'assist']],
  'js/chat/space-chat.js': [['/v1/history/', 'assist']],
  'js/chat/stream.js': [['/v1/assist/ws', 'assist']],
  'js/chat/studio-toolmodes.js': [['/v1/agents/', 'assist']],   // SPEC §891: /v1/agents/{id}/tool-modes (nginx: agents/.*)
  'js/chat/trash-ui.js': [['/v1/history/', 'assist']],
  'js/chat/trash.js': [['/v1/history/', 'assist'], ['/v1/spaces/', 'mem0']],
  'js/project-move-ui.js': [['/v1/spaces/', 'assist']],
  'js/chat/page/data.js': [['/v1/history/', 'assist']],
  'js/tabs/collega-app-tokens.js': [['/v1/app/pair', 'assist']],
  'js/tabs/github-app.js': [['/v1/code/github-app', 'assist']],
  // SPEC §234: the base of the import routes and the upload path; the real routes are checked in import-chats.test.mjs
  'js/tabs/import-chats-model.js': [['/v1/onboarding/import/export', 'skip']],
  'js/tabs/import-chats.js': [['/v1/onboarding/import', 'skip']],
  'js/tabs/github-connect.js': [['/v1/github', 'assist']],
  'js/tabs/github-connect-dialog.js': [['/v1/github', 'assist']],   // SPEC §996: device/start, device/{id}/poll (nginx: github/device/…)
  'js/tabs/google-connect.js': [['/v1/users/', 'mem0']],   // SPEC §310: eri-brain-api, the person's own Google accounts
  'js/tabs/google-drive.js': [['/v1/users/', 'mem0']],   // SPEC §862: eri-brain-api, the person's own Drive folders
  'js/tabs/paid-models.js': [['/v1/models/paid', 'assist']],
  'js/chat/page/board.js': [['/v1/app/tasks-bg/', 'samples']],   // SPEC §915: the chat board's stop / start (a bgtasks id, a card id)
  'js/mail/client.js': [['/v1/mail', 'samples']],   // SPEC §941: ERI Mail, the prefix of every call (the shapes are in SAMPLES)
  'js/finance/contract.js': [['/v1/finance/view/', 'samples']],   // SPEC §902: viewPath(name, params), the contract's closed list of reads
  'js/work/api.js': [['/v1/spaces/', 'mem0'], ['/v1/me/work', 'mem0'], ['/v1/project-faces', 'mem0']],
  'js/tabs/grafo.js': [['/v1/graph/', 'mem0']],
  'js/tabs/journal.js': [['/v1/journal/', 'mem0']],
  'js/tabs/sessioni.js': [['/v1/sessions/', 'mem0']],
  // Impostazioni, split by section: the connector forms build the per-user/service paths
  'js/settings/connector-forms.js': [['/v1/users/', 'mem0'], ['/v1/services/', 'mem0']],
};
// Paths composed by helpers the expansion cannot follow: the shapes they build.
const SAMPLES = {
  // SPEC §915.7: the board card reads its task and stops the board, one card, or starts it
  'js/chat/page/board.js': ['/v1/app/tasks-bg/0123456789ab', '/v1/app/tasks-bg/0123456789ab/cancel', '/v1/app/tasks-bg/0123456789ab/board/start',
    '/v1/app/tasks-bg/0123456789ab/board/cards/k_0123abcd/stop'],
  // SPEC §81/§867: the viewer, the download and the card image of a sent file (the nginx allowlist must pass each)
  'js/chat/artifacts.js': ['/v1/artifacts/art_0123abcd/render', '/v1/artifacts/art_0123abcd/download',
    '/v1/artifacts/art_0123abcd/preview', '/v1/artifacts/art_0123abcd'],
  'js/chat/code-files.js': ['/v1/code/projects/pr_' + U + '/files', '/v1/code/projects/pr_' + U + '/file',
    '/v1/code/sessions/0123456789abcdef/files', '/v1/code/sessions/0123456789abcdef/file'],
  'js/chat/project-folders.js': ['/v1/history/folders/0123456789abcdef', '/v1/history/projects/0123456789abcdef'],
  // SPEC §902: every path the Finance page can ask (contract.js ALLOWED + the two per-account reads)
  'js/finance/contract.js': ['status', 'overview', 'net-worth', 'allocation', 'accounts', 'accounts/0b1f3c9a-1234-4abc-8def-0123456789ab/investment',
    'accounts/c1/bank', 'accounts/a%2Fb/bank', 'movers', 'goals', 'attention', 'cashflow', 'categories', 'sankey', 'recurring', 'budget',
    'envelopes', 'daily-spend', 'waterfall', 'transfers', 'subscriptions', 'affordability', 'daily-spend/day', 'plan/prepare', 'plan/write', 'plan/setting',
    // the cash-flow reads, the person's own plan switches and the household split: the 2026-12-25 `part_off` bug (404 at nginx, never reached brain-assist)
    'native/plan/setting', 'native/institutions', 'household/split', ...['status', 'spendable', 'forecast', 'reserves', 'recurring', 'occurrences', 'roles', 'transfers', 'period', 'allocation', 'report', 'activities', 'role-report', 'activities/12/ledger', 'activities/12/plan'].map(c => `cashflow/${c}`),
    // SPEC 922 and 926: the assets, the stakes and the entities (reads), and the person's own direct edits (POST)
    'liabilities', 'assets', 'assets/ast_1', 'assets/ast_1/valuations', 'assets/ast_1/profitability', 'assets/ast_1/transactions', 'assets/ast_1/documents', 'assets/ast_1/stake',
    'assets/ast_1/shareholder-loans', 'assets/reconciliation', 'assets/providers', 'assets/resolve', 'assets/household', 'assets/prepare', 'assets/write',
    'entities', 'entities/ent_1', 'entities/ent_1/register', 'entities/ent_1/accounts'].map(p => `/v1/finance/view/${p}`),
  // SPEC §941: every path the Posta page can ask (js/mail/client.js), with an IMAP-style and a Gmail-style message id
  'js/mail/client.js': ['/v1/mail/mailboxes', '/v1/mail/providers', '/v1/mail/discover',
    ...['folders', 'messages', 'usage', 'sync', 'changes'].map(p => `/v1/mail/mailboxes/gmail-a1b2c3/${p}`),
    '/v1/mail/mailboxes/work-imap/threads/0a1b2c3d~PHJvb3Q', '/v1/mail/mailboxes/gmail-a1b2c3/threads/18c0ffee',
    ...['g:18c0ffee', 'i:0a1b2c3d.7.42'].flatMap(m => [`/v1/mail/mailboxes/gmail-a1b2c3/messages/${m}`,
      `/v1/mail/mailboxes/gmail-a1b2c3/messages/${m}/html`, `/v1/mail/mailboxes/gmail-a1b2c3/messages/${m}/source`,
      `/v1/mail/mailboxes/gmail-a1b2c3/messages/${m}/attachments/p0/preview`, `/v1/mail/mailboxes/gmail-a1b2c3/messages/${m}/attachments/p12/download`]),
    // slices 2-5: the copy, organise, compose, assist and the rules (a second nginx location), with a job, an undo, an export and a rule id
    '/v1/mail/mailboxes/work-imap',
    ...['estimate', 'backfill', 'jobs', 'export', 'data', 'actions', 'compose', 'assist', 'rules', 'rules/order', 'rules/export', 'rules/import',
      'jobs/j0123456789abcdef', 'jobs/j0123456789abcdef/start', 'jobs/j0123456789abcdef/pause', 'jobs/j0123456789abcdef/resume',
      'jobs/j0123456789abcdef/cancel', 'jobs/j0123456789abcdef/retry', 'actions/u0123456789abcdef/undo', 'exports/x0123456789abcdef',
      'rules/r0123456789ab', 'rules/r0123456789ab/enable', 'rules/r0123456789ab/disable', 'rules/r0123456789ab/preview', 'rules/r0123456789ab/apply',
      'rules/r0123456789ab/compile/sieve', 'rules/r0123456789ab/compile/gmail'].map(p => `/v1/mail/mailboxes/work-imap/${p}`),
    // SPEC §941.5F: the agents' mailboxes (three reads) and the owner's existing draft decision
    '/v1/mail/agents', '/v1/mail/agents/profile:support/timeline', '/v1/mail/agents/assistant:assistant/timeline', '/v1/mail/agents/agent:ag_0123abcd/timeline',
    '/v1/mail/agents/profile:support/entries/0123456789abcdef01234567', '/v1/mail/profiles-drafts/d0123456789ab/approve', '/v1/mail/profiles-drafts/d0123456789ab/reject'],
  // SPEC §805 shared folders: invite/members/role/remove, accept/decline (the server's own routes)
  'js/chat/shared-folders.js': ['/v1/history/projects/0123456789abcdef/shares',
    '/v1/history/projects/0123456789abcdef/shares/bob', '/v1/history/projects/0123456789abcdef/share-candidates',
    '/v1/history/shared-invitations/0123456789abcdef/accept',
    '/v1/history/shared-invitations/0123456789abcdef/decline'],
  // work/api.js app(sid, path): brain-assist's /v1/app/spaces/<sid><path>.
  'js/work/api.js#app': ['hub', 'code', 'architecture', 'forks', 'forks/cleanup', 'forks/graph', 'forks/commit',
    'links/check', 'tracker', 'tracker/preview', 'tracker/import', 'tracker/webhook', 'tracker/webhook/test']
    .map(s => `/v1/app/spaces/ws_${U}/projects/pr_${U}/${s}`)
    .concat([`/v1/app/spaces/ws_${U}/agent-policy`, `/v1/app/spaces/ws_${U}/tickets/ERI-12/eri`,
      `/v1/app/spaces/ws_${U}/tickets/tk_${U}/eri/execute`, `/v1/app/spaces/ws_${U}/tickets/ERI-12/close-with-pr`,
      `/v1/app/spaces/ws_${U}/attachments/ta_${U}`]),
};

// Literals that are a helper's prefix, not a path: their SAMPLES stand for them.
// URLs brain-assist sends and the dashboard renders as `/assist` + url (an
// <img>, a link): no literal to find, so their shapes are listed here.
const SERVER_SENT = [
  ['js/tabs/news-model.js imageSrc', '/v1/news/image/42'],
  ['js/chat/citations.js fileUrl', '/v1/app/document/file'],
  ['js/chat/page/turns.js approval image', '/v1/app/approvals/0123456789abcdef0123456789abcdef/image'],
];

const EXACT = { 'js/work/api.js': { '/v1/app/spaces/${enc(sid)}${path}': 'js/work/api.js#app' } };

const LIT = /(['"`])(\/(?:assist\/)?v1\/(?:\\.|(?!\1)[^\\])*)\1/g;

/** [{ file, lit, side, paths }] for every brain-assist call site. */
export function dashboardAssistPaths() {
  const out = []; const unclassified = [];
  for (const abs of walk(join(DASH, 'js'), '.js')) {
    const file = relative(DASH, abs);
    const src = readFileSync(abs, 'utf8').replace(/\/\*[\s\S]*?\*\//g, m => m.replace(/[^\n]/g, ' '));
    for (const m of src.matchAll(LIT)) {
      const lineStart = src.lastIndexOf('\n', m.index) + 1;
      const before = src.slice(lineStart, m.index);
      if (/(^|[^:])\/\//.test(before)) continue; // line comment
      const lit = m[2];
      const callee = (src.slice(Math.max(0, m.index - 80), m.index).match(/([A-Za-z_$][\w$.]*)\(\s*$/) || [])[1] || '';
      const tpl = lit + concatTail(src, m.index + m[0].length);
      let side = '';
      const exact = (EXACT[file] || {})[lit];
      if (exact) { out.push({ file, lit, paths: SAMPLES[exact] }); continue; }
      if (lit.startsWith('/assist/')) side = 'assist';
      else if (/(^|\.)assist$|^rawAssist$|^transport$/i.test(callee)) side = 'assist';
      else if (/(^|\.)(api|mem)$/.test(callee)) side = 'mem0';
      else {
        const hit = (INDIRECT[file] || []).find(([p]) => lit.startsWith(p));
        if (hit) side = hit[1]; else { unclassified.push(`${file}: ${lit}`); continue; }
      }
      if (side === 'assist') out.push({ file, lit: tpl, paths: expand(tpl) });
      if (side === 'samples') out.push({ file, lit, paths: SAMPLES[file] });
    }
  }
  for (const [file, p] of SERVER_SENT) out.push({ file, lit: p, paths: [p] });
  return { out, unclassified };
}

test('every /v1/ literal of the dashboard is classified (assist, eri-brain-api or listed)', () => {
  const { unclassified } = dashboardAssistPaths();
  assert.deepEqual(unclassified, [], 'add these to INDIRECT in assist-allowlist.test.mjs:\n' + unclassified.join('\n'));
});

test('nginx lets every brain-assist path the dashboard calls through', () => {
  const re = allowRegex();
  const { out } = dashboardAssistPaths();
  assert.ok(out.length > 150, `only ${out.length} call sites found: the extractor is broken`);
  const missing = out.filter(c => !c.paths.some(p => re.test('/assist' + p)))
    .map(c => `${c.file}: ${c.lit}  (e.g. ${c.paths[0]})`);
  assert.deepEqual(missing, [], 'blocked by nginx.conf (404):\n' + missing.join('\n'));
});

test('every brain-assist path the dashboard calls is a real brain-assist route', () => {
  const routes = assistRoutes();
  assert.ok(routes.length > 200, `only ${routes.length} routes found: the extractor is broken`);
  const { out } = dashboardAssistPaths();
  const unknown = out.filter(c => !c.paths.some(p => routes.some(r => r.test(p))))
    .map(c => `${c.file}: ${c.lit}`);
  assert.deepEqual(unknown, [], 'no brain-assist route for:\n' + unknown.join('\n'));
});

test('the allowlist stays an allowlist', () => {
  const re = allowRegex();
  for (const no of ['/assist/v1/internal/push/infra', '/assist/v1/code/internal/x', '/assist/v1/app/spaces',
    '/assist/v1/anything', '/assist/v1/news/../internal/x',
    '/assist/v1/app/spaces/ws_' + U + '/tickets']) assert.ok(!re.test(no), no);
});

test('SPEC §761: the desktop apps read and mark the notification archive; deleting and everything else stays out', () => {
  const re = allowRegex();
  for (const ok of ['app/notifications', 'app/notifications/read-all', 'app/notifications/n_0123abcd/read']) assert.ok(re.test('/assist/v1/' + ok), ok);
  for (const no of ['app/notifications/', 'app/notifications/unread-count/x', 'app/notifications/n_1', 'app/notifications/n_1/read/x',
    'app/notifications/../internal/x', 'app/notifications/a b/read', 'app/notify/send', 'app/notificationsx']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('SPEC §208: the desktop handoff passes nginx, the claim does not (it goes through the reverse proxy)', () => {
  const re = allowRegex();
  assert.ok(re.test('/assist/v1/desktop/handoff'));
  for (const no of ['/assist/v1/desktop/claim', '/assist/v1/desktop', '/assist/v1/desktop/', '/assist/v1/desktop/handoff/x',
    '/assist/v1/desktop/handoffx']) assert.ok(!re.test(no), no);
});

test('SPEC §221: the Live Brain View routes pass nginx, nothing next to them does', () => {
  const re = allowRegex();
  for (const ok of ['/assist/v1/brain/live', '/assist/v1/brain/live/status', '/assist/v1/brain/resolve']) assert.ok(re.test(ok), ok);
  for (const no of ['/assist/v1/brain', '/assist/v1/brain/', '/assist/v1/brain/live/', '/assist/v1/brain/live/x',
    '/assist/v1/brain/resolve/x', '/assist/v1/brain/liv', '/assist/v1/brain/../internal/x']) assert.ok(!re.test(no), no);
});

test('SPEC §221: the allowlisted location streams (no buffering, long read timeout, no admin token)', () => {
  const conf = readFileSync(join(DASH, 'nginx.conf'), 'utf8');
  const start = conf.indexOf('location ~ "^/assist/v1/(');
  const block = conf.slice(start, conf.indexOf('\n    }\n', start));
  assert.match(block, /proxy_buffering off;/);
  assert.match(block, /proxy_http_version 1\.1;/);
  const read = block.match(/proxy_read_timeout (\d+)s;/);
  assert.ok(read && Number(read[1]) >= 600, 'the stream needs a long read timeout');
  assert.match(block, /proxy_set_header Authorization "";/);
  assert.match(block, /proxy_set_header X-Admin-Token "";/);
});

test('SPEC §263: the email card routes pass nginx, nothing next to them does', () => {
  const re = allowRegex();
  const id = 'mc_' + '0123456789abcdef'.repeat(2);
  for (const ok of [`mail/cards/${id}`, `mail/cards/${id}/send`, `mail/cards/${id}/undo`,
    `mail/cards/${id}/rewrite`, `mail/cards/${id}/check`, 'mail/send-policy']) {
    assert.ok(re.test('/assist/v1/' + ok), ok);
  }
  for (const no of ['mail', 'mail/cards', 'mail/cards/x', `mail/cards/${id}/delete`, `mail/cards/${id}/send/x`,
    `mail/cards/${id.toUpperCase()}`, 'mail/send', 'mail/send-policy/x', 'mail/accounts']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('SPEC §865: the email card attachment previews pass nginx (thumb and preview; `page` is for the apps), nothing next to them does', () => {
  const re = allowRegex();
  const id = 'mc_' + '0123456789abcdef'.repeat(2);
  for (const ok of [`mail/cards/${id}/attachments/0/thumb`, `mail/cards/${id}/attachments/12/preview`]) assert.ok(re.test('/assist/v1/' + ok), ok);
  for (const no of [`mail/cards/${id}/attachments`, `mail/cards/${id}/attachments/0`, `mail/cards/${id}/attachments/0/original`,
    `mail/cards/${id}/attachments/0/page`, `mail/cards/${id}/attachments/x/thumb`, `mail/cards/${id}/attachments/0/thumb/x`,
    `mail/cards/${id.toUpperCase()}/attachments/0/thumb`]) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('SPEC §867: the card image of a sent file passes nginx next to render and download, nothing else under an artifact does', () => {
  const re = allowRegex();
  for (const ok of ['artifacts/art_0123abcd/preview', 'artifacts/art_0123abcd/download', 'artifacts/art_0123abcd/render']) {
    assert.ok(re.test('/assist/v1/' + ok), ok);
  }
  for (const no of ['artifacts/art_0123abcd/previews', 'artifacts/art_0123abcd/preview/x', 'artifacts/art_0123abcd/original']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('SPEC §845: the mail profile routes pass nginx, nothing next to them does', () => {
  const re = allowRegex();
  for (const ok of ['mail/profiles', 'mail/profiles/support', 'mail/profiles-lists', 'mail/profiles-spam', 'mail/profiles-audit',
    'mail/profiles-drafts', 'mail/profiles-drafts/d0123456789ab/approve', 'mail/profiles-drafts/d0123456789ab/reject',
    'mail/profiles-archive', 'mail/profiles-archive/a0123456789ab/confirm']) {
    assert.ok(re.test('/assist/v1/' + ok), ok);
  }
  for (const no of ['mail/profiles/Support', 'mail/profiles/a/b', 'mail/profiles-x', 'mail/profiles-drafts/x/approve',
    'mail/profiles-drafts/d0123456789ab/send', 'mail/profiles-archive/a0123456789ab/delete', 'mail/profiles/']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('the secure setup card routes pass nginx, nothing next to them does', () => {
  const re = allowRegex();
  const id = 'sc_' + '0123456789abcdef'.repeat(2);
  for (const ok of [`secret-cards/${id}`, `secret-cards/${id}/save`, `secret-cards/${id}/cancel`]) {
    assert.ok(re.test('/assist/v1/' + ok), ok);
  }
  for (const no of ['secret-cards', 'secret-cards/x', `secret-cards/${id}/delete`, `secret-cards/${id}/save/x`,
    `secret-cards/${id.toUpperCase()}`, 'secret-cards/list']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('the discovery file route passes nginx, nothing next to it does (SPEC §838.8)', () => {
  const re = allowRegex();
  assert.ok(re.test('/assist/v1/setup/discovery'));
  for (const ok of ['setup/host-changes', 'setup/host-changes/changeset', 'setup/host-changes/0123456789abcdef/approve', 'setup/host-changes/0123456789abcdef/reject']) {
    assert.ok(re.test('/assist/v1/' + ok), ok);
  }
  for (const no of ['setup', 'setup/', 'setup/discovery/x', 'setup/discover', 'setup/discovery.json', 'setup/host-changes/x', 'setup/host-changes/0123456789abcdef', 'setup/host-changes/0123456789abcdef/apply', 'setup/host-changes/changeset/x']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('the secure setup card route never logs or spills its body (SPEC §838)', () => {
  const conf = readFileSync(join(DASH, 'nginx.conf'), 'utf8');
  assert.doesNotMatch(conf, /\$request_body/, 'no log format or header may use the request body');
  const i = conf.indexOf('location ~ "^/assist/v1/(secret-cards/');
  assert.ok(i > 0, 'the card location is missing');
  const block = conf.slice(i, conf.indexOf('\n    }\n', i));
  assert.match(block, /access_log off;/);
  assert.match(block, /client_body_buffer_size 64k;/);
  assert.match(block, /client_body_in_file_only off;/);
  assert.match(block, /client_max_body_size 64k;/);
  // the default nginx access log carries the request LINE only; none of the card routes has a value in its URL
  assert.match(block, /rewrite \^\/assist/);
});

// SPEC §247: the OAuth return for tool sources. There is NO unauthenticated callback route: the
// provider sends the browser to a page of the dashboard (behind its login), which posts the code to
// brain-assist with the person's own session. These are the only paths involved, all under /mcp/.
test('nginx lets the MCP OAuth start, callback and disconnect through (and nothing wider)', () => {
  const re = allowRegex();
  for (const p of ['/assist/v1/mcp/oauth/callback', '/assist/v1/mcp/servers/0123456789abcdef/oauth/start',
    '/assist/v1/mcp/servers/0123456789abcdef/oauth/disconnect']) {
    assert.ok(re.test(p), `${p} must reach brain-assist`);
  }
  assert.ok(!re.test('/assist/v1/internal/mcp/oauth/callback'), 'internal routes stay closed');
  assert.ok(!re.test('/assist/v1/oauth/callback'), 'no generic callback outside /mcp');
});

test('the dashboard calls the MCP OAuth routes that brain-assist really has', () => {
  const src = readFileSync(join(DASH, 'js/chat/studio-ui.js'), 'utf8');
  for (const lit of ['/oauth/start', '/oauth/disconnect', '/v1/mcp/oauth/callback']) {
    assert.ok(src.includes(lit), lit);
  }
});

// SPEC §426: agent triggers. The signed webhook is for the LAN and the VPN only: it is NOT in the edge allowlist (the edge
// answers 404 for anything not listed), while the management routes ride on the existing `agents/.*` entry.
test('nginx does not let the agent webhook through, and still lets its management routes', () => {
  const re = allowRegex();
  for (const no of ['hooks/agent/hk_0123456789abcdef', 'hooks/agent', 'hooks/agent/', 'hooks', 'hooks/agent/hk_1/x',
    'internal/hooks/agent/hk_0123456789abcdef']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
  for (const ok of ['agents/ag_1/hooks', 'agents/ag_1/hooks/hk_0123456789abcdef', 'agents/ag_1/hooks/hk_0123456789abcdef/rotate']) {
    assert.ok(re.test('/assist/v1/' + ok), ok);
  }
});

test('SPEC §184: a skill\'s scripts switch passes nginx, nothing next to it does', () => {
  const re = allowRegex();
  assert.ok(re.test('/assist/v1/skills/ui-ux-pro-max/scripts'));
  for (const no of ['skills/ui-ux-pro-max/scripts/x', 'skills/UI/scripts', 'skills//scripts', 'skills/a/script', 'skills/a/scripts/']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('SPEC §863: the share card routes pass nginx, nothing next to them does', () => {
  const re = allowRegex();
  for (const ok of ['share/drafts/0123abcd', 'share/drafts/0123abcd/select', 'share/drafts/0123abcd/files/0/thumb',
    'share/drafts/0123abcd/files/12/preview']) assert.ok(re.test('/assist/v1/' + ok), ok);
  for (const no of ['share', 'share/drafts', 'share/drafts/x', 'share/drafts/0123ABCD', 'share/drafts/0123abcd/delete',
    'share/drafts/0123abcd/files/0/original', 'share/drafts/0123abcd/files/x/thumb', 'share/drafts/0123abcd/select/x']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});

test('2026-12-25: EVERY read of the Finance contract passes nginx (the generic check above needs only one sample per file to pass)', () => {
  const re = allowRegex();
  const src = readFileSync(join(DASH, 'js/finance/contract.js'), 'utf8');
  const block = /const ALLOWED = \{([\s\S]*?)\n\};/.exec(src);
  assert.ok(block, 'the ALLOWED table of contract.js moved: update this test');
  const names = [...block[1].matchAll(/^\s*(?:'([^']+)'|([a-z-]+)):/gm)].map(m => m[1] || m[2]);
  assert.ok(names.includes('native/plan/setting') && names.length > 30, `only ${names.length} reads found: the extractor is broken`);
  const blocked = names.filter(n => !re.test('/assist/v1/finance/view/' + n) || !nginxFinance('GET', '/assist/v1/finance/view/' + n));
  assert.deepEqual(blocked, [], 'blocked by nginx.conf (the screen would show «part not active», a 404 that never reaches brain-assist):\n' + blocked.join('\n'));
});

// nginx picks an exact `location =` first, then the FIRST matching regex location in file order; `limit_except M { deny all; }` lets ONLY M (and HEAD with GET) through.
function finLocations() {
  const conf = readFileSync(join(DASH, 'nginx.conf'), 'utf8');
  const out = [];
  for (const m of conf.matchAll(/location (=|~) (?:"([^"]*)"|(\/assist\/v1\/finance\/view\/\S*)) \{([\s\S]*?)\n    \}/g)) {
    const pat = m[2] || m[3];
    if (!pat.includes('/assist/v1/') || !pat.includes('finance/view')) continue;
    const lim = /limit_except ([A-Z ]+)\{/.exec(m[4]);
    out.push({ exact: m[1] === '=', pat, rx: m[1] === '=' ? null : new RegExp(m[2]), allow: lim ? new Set([...lim[1].trim().split(/\s+/), ...(lim[1].includes('GET') ? ['HEAD'] : [])]) : null, body: /client_max_body_size (\S+);/.exec(m[4])?.[1] });
  }
  return out;
}
function nginxFinance(method, path) {
  const locs = finLocations();
  const hit = locs.find(l => l.exact && l.pat === path) || locs.find(l => !l.exact && l.rx.test(path));
  return hit && (!hit.allow || hit.allow.has(method)) ? hit : null;
}

test('2026-12-25: EVERY write of the Finance contract passes nginx with its own method (bank link, sync, connections, statement, household, plan, assets)', () => {
  const src = readFileSync(join(DASH, 'js/finance/contract.js'), 'utf8');
  const posts = /export const POSTS = \{([\s\S]*?)\};/.exec(src)[1];
  const writes = /export const WRITES = \{([^}]*)\}/.exec(src)[1];
  const keys = t => [...t.matchAll(/(?:'([^']+)'|\b([a-z-]+)):\s*\[/g)].map(m => m[1] || m[2]);
  const calls = [
    ...keys(posts).map(k => ['POST', k]), ...keys(writes).map(k => ['PUT', k]),
    ...['prepare', 'write'].map(k => ['POST', 'assets/' + k]),
    ['GET', 'link/0123456789abcdef0123456789abcdef'],
    ['PUT', 'household/split/settings'], ['POST', 'household/split/settings/agree'], ['PUT', 'household/split/income'], ['POST', 'household/common'],
    ['DELETE', 'household/common/12'], ['POST', 'household/split/settle'], ['DELETE', 'household/split/settle/7'], ['PUT', 'household/consent'],
  ];
  assert.ok(calls.some(c => c[1] === 'connections/remove') && calls.some(c => c[1] === 'statement') && calls.some(c => c[1] === 'plan/setting'), 'the extractor lost a write: update this test');
  const blocked = calls.filter(([m, p]) => !nginxFinance(m, '/assist/v1/finance/view/' + p)).map(([m, p]) => `${m} ${p}`);
  assert.deepEqual(blocked, [], 'blocked by nginx.conf (404/405 before brain-assist):\n' + blocked.join('\n'));
  assert.equal(nginxFinance('POST', '/assist/v1/finance/view/statement').body, '6m');
  assert.equal(nginxFinance('POST', '/assist/v1/finance/view/overview'), null, 'a read path must not accept writes');
  assert.equal(nginxFinance('POST', '/assist/v1/finance/view/portfolio/activities'), null, 'not part of the contract: stays closed');
});

test('2026-12-26: the people-ingest settings and the addresses to confirm pass nginx with every method they use, and nothing else does', () => {
  const re = allowRegex();
  const id = '0123456789abcdef';
  // GET prefs, PUT prefs, GET candidates, POST confirm, POST dismiss (nginx decides on the path; the method is brain-assist's)
  for (const ok of ['people-ingest/prefs', 'people-ingest/candidates', `people-ingest/candidates/${id}/confirm`, `people-ingest/candidates/${id}/dismiss`]) {
    assert.ok(re.test('/assist/v1/' + ok), ok);
  }
  for (const no of ['people-ingest', 'people-ingest/', 'people-ingest/run', 'people-ingest/candidates/', `people-ingest/candidates/${id}`, 'people-ingest/candidates/zz/confirm',
    `people-ingest/candidates/${id}/confirm/x`, `people-ingest/candidates/${id}/link`, 'people-ingest/../internal/jobs/people-ingest', 'internal/jobs/people-ingest']) {
    assert.equal(re.test('/assist/v1/' + no), false, no);
  }
});
