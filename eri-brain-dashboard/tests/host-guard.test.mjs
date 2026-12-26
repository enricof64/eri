// SPDX-License-Identifier: MPL-2.0
// The LAN port 8769 injects the admin token, so it must not answer a Host
// name an attacker could control (DNS rebinding, #380). These tests read the
// same regexes nginx uses from nginx.conf; a throwaway nginx run with
// `nginx -t` and Host probes is in the PR that introduced them.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');

function hostMap() {
  const block = conf.match(/map \$host \$brain_lan_host_ok \{([\s\S]*?)\n\s*\}/);
  assert.ok(block, 'map $host $brain_lan_host_ok is missing');
  const rx = [];
  for (const line of block[1].split('\n')) {
    const m = line.match(/^\s*"~(.*)"\s+1;\s*$/);
    if (m && !m[1].includes('${')) rx.push(new RegExp(m[1]));
  }
  return (host) => rx.some((r) => r.test(host));
}

test('8769 answers IP literals, localhost and private LAN names', () => {
  const ok = hostMap();
  for (const h of ['localhost', '127.0.0.1', '192.168.0.10', '[::1]', '[fd00::1]', 'nas',
    'eri-brain-dashboard', 'eri.local', 'box.lan', 'srv.home.arpa', 'x.internal', 'host.tail1234.ts.net'])
    assert.ok(ok(h), h);
});

test('8769 refuses public names, including look-alikes of local ones', () => {
  const ok = hostMap();
  for (const h of ['evil.example.com', 'attacker.com', '127.0.0.1.nip.io', 'localhost.evil.com',
    'evil.local.example.com', 'lan.example.com', '-bad', ''])
    assert.ok(!ok(h), h || '(empty)');
});

test('only the LAN port rejects; the OIDC port 8770 is not affected', () => {
  const m = conf.match(/map "\$server_port:\$brain_lan_host_ok" \$brain_reject_host \{([\s\S]*?)\}/);
  assert.ok(m, 'map $brain_reject_host is missing');
  assert.match(m[1], /"8769:0"\s+1;/);
  assert.doesNotMatch(m[1], /8770/);
  assert.match(conf, /if \(\$brain_reject_host\) \{ return 421; \}/);
});

test('the extra host list is substituted by envsubst, or it would stay literal', () => {
  assert.match(conf, /"~\^\(\$\{DASHBOARD_LAN_HOSTS\}\)\$"\s+1;/);
  const docker = readFileSync(new URL('../start.sh', import.meta.url), 'utf8');   // the one copy of the whitelist
  assert.match(docker, /envsubst '[^']*\$\{DASHBOARD_LAN_HOSTS\}[^']*'/);
});

test('no wildcard CORS anywhere in the dashboard proxy', () => {
  assert.doesNotMatch(conf, /Access-Control-Allow-Origin\s+\*/);
});

// ── Internal port 8770: only the sign-in proxies may speak on it ─────────────────────────────────────────────────
function peerDecider(peers) {
  const m = conf.match(/map \$remote_addr \$brain_peer_ok \{([\s\S]*?)\n\s*\}/);
  assert.ok(m, 'map $remote_addr $brain_peer_ok is missing');
  const line = m[1].match(/"~(.*)"\s+1;/);
  assert.ok(line, 'the peer pattern is missing');
  const rx = new RegExp(line[1].replace('${DASHBOARD_LOGIN_PEERS}', peers));
  const rej = conf.match(/map "\$server_port:\$brain_peer_ok" \$brain_reject_peer \{([\s\S]*?)\}/);
  assert.ok(rej, 'map $brain_reject_peer is missing');
  assert.match(rej[1], /"8770:0"\s+1;/);
  assert.doesNotMatch(rej[1], /8769/);
  // true = the request is refused with 403
  return (port, addr) => `${port}:${rx.test(addr) ? 1 : 0}` === '8770:0';
}

test('8770 refuses a peer outside the sign-in proxies, with the allowlist set', () => {
  const refused = peerDecider('192\\.0\\.2\\.(12|15|16|17)');
  assert.ok(!refused('8770', '192.0.2.12'));
  assert.ok(!refused('8770', '192.0.2.17'));
  for (const a of ['192.0.2.18', '192.0.2.120', '198.51.100.12', '127.0.0.1', 'x192.0.2.12'])
    assert.ok(refused('8770', a), a);
});

test('8769 and its 127.0.0.1 healthcheck are never refused by the peer rule', () => {
  const refused = peerDecider('192\\.0\\.2\\.12');
  for (const a of ['127.0.0.1', '198.51.100.9', '192.0.2.99']) assert.ok(!refused('8769', a), a);
});

test('the default `.*` keeps existing installs working (no restriction)', () => {
  const refused = peerDecider('.*');
  for (const a of ['192.0.2.12', '198.51.100.9']) assert.ok(!refused('8770', a), a);
});

test('the peer check runs in the shared server block and the variable is substituted', () => {
  assert.match(conf, /if \(\$brain_reject_peer\) \{ return 403; \}/);
  const sh = readFileSync(new URL('../start.sh', import.meta.url), 'utf8');
  assert.match(sh, /envsubst '[^']*\$\{DASHBOARD_LOGIN_PEERS\}[^']*'/);
  assert.match(sh, /DASHBOARD_LOGIN_PEERS="\$\{DASHBOARD_LOGIN_PEERS:-\.\*\}"/);
});
