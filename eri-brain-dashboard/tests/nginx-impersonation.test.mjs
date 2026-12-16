// SPDX-License-Identifier: MPL-2.0
// nginx (SPEC 321): the session cookie and the LAN marker reach eri-brain-api and the
// RAG only through nginx's own variables (client values are overwritten), and
// the proxies that ignore the session are closed while it is active.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
const body = name => {
  const i = conf.indexOf(name);
  assert.ok(i > 0, name);
  return conf.slice(i, conf.indexOf('\n    }', i));
};

test('session cookie is mapped only on the authenticated port, LAN marker only on the LAN port', () => {
  assert.match(conf, /map \$server_port \$brain_impersonation \{\s*default\s+"";\s*"8770"\s+\$cookie_eri_imp;/);
  assert.match(conf, /map \$server_port \$brain_origin \{\s*default\s+"lan";\s*"8770"\s+"";/);
});

test('every location that proxies to eri-brain-api or the RAG overwrites both headers', () => {
  for (const loc of ['location /api/v1/ask/answer', 'location /api/ {', 'location /rag/ {', 'location = /_auth/admin']) {
    const b = body(loc);
    assert.match(b, /proxy_set_header X-Brain-Impersonation \$brain_impersonation;/, loc);
    assert.match(b, /proxy_set_header X-Brain-Origin \$brain_origin;/, loc);
  }
});

test('while a session is active, the proxies that would act as the administrator are closed', () => {
  assert.match(body('location /voice/'), /if \(\$imp_active\) \{ return 403; \}/);
  const lines = conf.split('\n');
  const at = lines.findIndex(l => l.trim().startsWith('location ~ "^/assist/v1/'));
  assert.ok(at > 0);
  assert.ok(lines.slice(at, at + 4).some(l => l.includes('if ($imp_active) { return 403; }')));
});

test('the proxy secret that vouches for X-Forwarded-Email is sent only on the authenticated port', () => {
  assert.match(conf, /map \$server_port \$brain_proxy_secret \{\s*default\s+"";\s*"8770"\s+"\$\{BRAIN_PROXY_SECRET\}";/);
  for (const loc of ['location /api/v1/ask/answer', 'location /api/ {', 'location /rag/ {', 'location = /_auth/admin']) {
    assert.match(body(loc), /proxy_set_header X-Brain-Proxy-Secret \$brain_proxy_secret;/, loc);
  }
});
