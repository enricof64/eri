// SPDX-License-Identifier: AGPL-3.0-only
// Audit 2026-11-29 (S4): every location that makes nginx inject the service token or the admin token refuses a cross-site
// request (Origin present and different from Host) BEFORE proxying. A cookie-less request from another web page would otherwise
// carry the token for it. Locations that clear the headers, are `internal`, or only serve static files are exempt.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');

function locations() {
  const out = [];
  const re = /^\s*location\s+([^{]+)\{/gm;
  let m;
  while ((m = re.exec(conf))) {
    let depth = 1, i = re.lastIndex;
    while (depth && i < conf.length) { const c = conf[i++]; if (c === '{') depth++; else if (c === '}') depth--; }
    out.push({ head: m[1].trim(), body: conf.slice(re.lastIndex, i) });
  }
  return out;
}

const injects = b => /proxy_set_header\s+X-Admin-Token\s+\$brain_admin_token/.test(b) ||
  /proxy_set_header\s+Authorization\s+"Bearer \$\{BRAIN_REST_TOKEN\}"/.test(b);

test('every proxy location that injects a token has the cross-origin refusal', () => {
  const inj = locations().filter(l => injects(l.body) && !/^\s*internal;/m.test(l.body));
  assert.ok(inj.length >= 3, 'expected /api/, /rag/ and ask/answer, got ' + inj.map(l => l.head));
  for (const l of inj) assert.match(l.body, /if \(\$assist_cross_origin\) \{ return 403; \}/, l.head);
});

test('the named locations are among them (a regex change cannot silently empty the check)', () => {
  const heads = locations().filter(l => injects(l.body)).map(l => l.head);
  for (const h of ['/api/', '/api/v1/ask/answer', '/rag/']) assert.ok(heads.includes(h), h);
});

function decider() {
  const m = conf.match(/map "\$http_origin#\$http_host#\$brain_proto" \$assist_cross_origin \{([^}]*)\}/);
  assert.ok(m, 'the cross-origin map must take scheme, Host (with port) and the vouched scheme');
  const rules = [...m[1].matchAll(/"([^"]+)"\s+(\d);/g)].map(r => [r[1], r[2]]);
  return (origin, host, proto = '') => {
    const v = `${origin}#${host}#${proto}`;
    for (const [pat, val] of rules) if (pat.startsWith('~') && new RegExp(pat.slice(1)).test(v)) return val;
    return m[1].match(/default\s+(\d);/)[1];
  };
}

test('the map: no Origin or Origin == Host passes, anything else is refused', () => {
  const decide = decider();
  assert.equal(decide('', 'brain.lan:8769'), '0');
  assert.equal(decide('http://brain.lan:8769', 'brain.lan:8769'), '0');
  assert.equal(decide('https://evil.example', 'brain.lan:8769'), '1');
  assert.equal(decide('null', 'brain.lan:8769'), '1');
});

test('the map: the port is part of the authority', () => {
  const decide = decider();
  assert.equal(decide('http://brain.lan:9999', 'brain.lan:8769'), '1');
  assert.equal(decide('http://brain.lan', 'brain.lan:8769'), '1');
  assert.equal(decide('https://brain.example.org:8443', 'brain.example.org'), '1');
});

test('the map: when the TLS terminator vouched for the scheme, it must match; otherwise it is not compared', () => {
  const decide = decider();
  assert.equal(decide('https://brain.example.org', 'brain.example.org', 'https'), '0');
  assert.equal(decide('http://brain.example.org', 'brain.example.org', 'https'), '1');
  assert.equal(decide('https://brain.example.org', 'brain.example.org', 'http'), '1');
  assert.equal(decide('http://brain.example.org', 'brain.example.org', ''), '0');   // LAN port / no X-Forwarded-Proto
});

test('the scheme is vouched for only on the authenticated port 8770', () => {
  const m = conf.match(/map "\$server_port:\$http_x_forwarded_proto" \$brain_proto \{([^}]*)\}/);
  assert.ok(m);
  assert.match(m[1], /default\s+"";/);
  assert.match(m[1], /"~\^8770:\(\?<p>https\?\)\$"\s+\$p;/);
});

test('brain-assist gets the browser Host and the vouched scheme, always overwritten', () => {
  // the location's regex contains `{n}` quantifiers, which the small parser above cannot split: read a window
  const i = conf.indexOf('proxy_pass $assist_upstream;');
  assert.ok(i > 0);
  const body = conf.slice(i, conf.indexOf('\n    }', i));
  assert.match(body, /proxy_set_header X-Eri-Host \$http_host;/);
  assert.match(body, /proxy_set_header X-Eri-Proto \$brain_proto;/);
});

test('no /api/codegraph/ route (nothing listens, it had no auth)', () => {
  assert.ok(!locations().some(l => /codegraph/.test(l.head)));
  assert.ok(!/codegraph:3112|cg_upstream/.test(conf));
});
