// SPDX-License-Identifier: AGPL-3.0-only
// `!<command>` owner-direct exec from the composer (SPEC §27.10). Pure logic
// only: the client-side half of the owner-only rule (a fast, friendly
// refusal before any round trip) and the parsing that decides whether a
// composer message is a command at all. The real, authoritative check is
// server-side (brain-assist's `require_owner`, then code-runner's own
// `Session.owner` check) — this file is not where that trust boundary is
// enforced, only where it must not be silently reachable from the UI.
import test from 'node:test';
import assert from 'node:assert/strict';

import * as C from '../js/chat/code.js';

test('directExecCommand recognises a leading ! and only a leading one', () => {
  assert.equal(C.directExecCommand('!docker ps'), 'docker ps');
  assert.equal(C.directExecCommand('!  docker ps  '), 'docker ps');
  assert.equal(C.directExecCommand('!'), null);          // nothing to run
  assert.equal(C.directExecCommand('!   '), null);
  assert.equal(C.directExecCommand(''), null);
  assert.equal(C.directExecCommand(null), null);
  // a `!` elsewhere in the text is an ordinary message, not a command
  assert.equal(C.directExecCommand('deploy! ship it'), null);
  assert.equal(C.directExecCommand('please run docker ps!'), null);
  // `!!` is kept to a single leading `!` stripped: the rest, including the
  // second `!`, is the command verbatim (no special "exclude" mode on the web)
  assert.equal(C.directExecCommand('!!docker ps'), '!docker ps');
});

test('directExecAllowed: never in a work space, whoever is viewing it', () => {
  assert.equal(C.directExecAllowed({ id: 's1' }), true);
  assert.equal(C.directExecAllowed({ id: 's1', space_id: null }), true);
  assert.equal(C.directExecAllowed({ id: 's1', space_id: 'ws_01JABCDEFGHJKMNPQRSTVWXYZ0' }), false);
  assert.equal(C.directExecAllowed(null), false);
});

test('direct-exec error codes map to translation keys; the forbidden reason does not (shown verbatim)', () => {
  assert.equal(C.errorKey('code.direct_exec_space'), 'tab.chat.code.err.direct_exec_space');
  assert.equal(C.errorKey('code.direct_exec_owner'), 'tab.chat.code.err.direct_exec_owner');
  assert.equal(C.errorKey('code.direct_exec_host_off'), 'tab.chat.code.err.direct_exec_host_off');
  assert.equal(C.errorKey('code.direct_exec_forbidden'), null);
});
