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
