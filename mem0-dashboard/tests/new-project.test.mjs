// SPDX-License-Identifier: AGPL-3.0-only
/**
 * New project helpers tests (js/chat/new-project.js).
 * Test buildNewProjectBody, validateNewProject, defaultNameFromUrl.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as NP from '../js/chat/new-project.js';

test('buildNewProjectBody maps scratch form to API body', () => {
  const form = {
    kind: 'scratch',
    name: 'alice-project',
    spaceId: 'personal:alice',
    description: 'My project',
    connectionId: 'conn-123',
    repoOwner: 'alice',
    private: true,
    license: 'mit',
    gitignore: 'Python',
  };
  const body = NP.buildNewProjectBody(form);
  assert.equal(body.kind, 'scratch');
  assert.equal(body.name, 'alice-project');
  assert.equal(body.space_id, 'personal:alice');
  assert.equal(body.description, 'My project');
  assert.equal(body.connection_id, 'conn-123');
  assert.equal(body.repo_owner, 'alice');
  assert.equal(body.private, true);
  assert.equal(body.license, 'mit');
  assert.equal(body.gitignore, 'Python');
  // Other kinds' fields should not be present
  assert.equal(body.source_url, undefined);
  assert.equal(body.git_init, undefined);
});

test('buildNewProjectBody maps fork form to API body', () => {
  const form = {
    kind: 'fork',
    name: 'my-fork',
    spaceId: 'personal:alice',
    description: 'Forked repo',
    connectionId: 'conn-456',
    sourceUrl: 'https://github.com/acme/tool',
  };
  const body = NP.buildNewProjectBody(form);
  assert.equal(body.kind, 'fork');
  assert.equal(body.name, 'my-fork');
  assert.equal(body.connection_id, 'conn-456');
  assert.equal(body.source_url, 'https://github.com/acme/tool');
  // Scratch-specific fields should not be present
  assert.equal(body.repo_owner, undefined);
  assert.equal(body.private, undefined);
  assert.equal(body.license, undefined);
});

test('buildNewProjectBody maps local form to API body', () => {
  const form = {
    kind: 'local',
    name: 'my-local',
    spaceId: 'personal:alice',
    description: 'Local project',
    gitInit: true,
    brainProject: true,
    openSession: true,
    task: 'Set up the project',
  };
  const body = NP.buildNewProjectBody(form);
  assert.equal(body.kind, 'local');
  assert.equal(body.name, 'my-local');
  assert.equal(body.git_init, true);
  assert.equal(body.brain_project, true);
  assert.equal(body.open_session, true);
  assert.equal(body.task, 'Set up the project');
  // Fork/scratch fields should not be present
  assert.equal(body.connection_id, undefined);
  assert.equal(body.source_url, undefined);
});

test('buildNewProjectBody trims strings and omits empty optional fields', () => {
  const form = {
    kind: 'scratch',
    name: '  alice  ',
    spaceId: 'personal:alice',
    description: '  ',
    connectionId: 'conn-789',
    license: '',
    gitignore: null,
  };
  const body = NP.buildNewProjectBody(form);
  assert.equal(body.name, 'alice');
  // Empty/whitespace fields should be undefined
  assert.equal(body.description, undefined);
  assert.equal(body.license, undefined);
  assert.equal(body.gitignore, undefined);
});

test('buildNewProjectBody defaults private to true and git_init/brain_project to true', () => {
  const form1 = {
    kind: 'scratch',
    name: 'proj',
    spaceId: 'personal:alice',
    connectionId: 'conn-x',
    private: undefined,
  };
  const body1 = NP.buildNewProjectBody(form1);
  assert.equal(body1.private, true);

  const form2 = {
    kind: 'local',
    name: 'proj',
    spaceId: 'personal:alice',
    gitInit: undefined,
    brainProject: undefined,
  };
  const body2 = NP.buildNewProjectBody(form2);
  assert.equal(body2.git_init, true);
  assert.equal(body2.brain_project, true);
});

test('validateNewProject requires name for scratch', () => {
  const form1 = {
    kind: 'scratch',
    name: '',
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form1), 'tab.chat.code.err.project_name_required');

  const form2 = {
    kind: 'scratch',
    name: '   ',
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form2), 'tab.chat.code.err.project_name_required');
});

test('validateNewProject requires name for local', () => {
  const form = {
    kind: 'local',
    name: '',
  };
  assert.equal(NP.validateNewProject(form), 'tab.chat.code.err.project_name_required');
});

test('validateNewProject validates name format (must start with alphanumeric)', () => {
  const form1 = {
    kind: 'scratch',
    name: '-invalid',
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form1), 'tab.chat.code.err.project_name_invalid');

  const form2 = {
    kind: 'scratch',
    name: '_invalid',
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form2), 'tab.chat.code.err.project_name_invalid');
});

test('validateNewProject allows valid names with dots, dashes, underscores', () => {
  const form1 = {
    kind: 'scratch',
    name: 'alice-project_v1.2',
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form1), null);

  const form2 = {
    kind: 'scratch',
    name: 'a',
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form2), null);
});

test('validateNewProject enforces max 100 char name limit', () => {
  const form = {
    kind: 'scratch',
    name: 'a'.repeat(101),
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form), 'tab.chat.code.err.project_name_invalid');

  const form2 = {
    kind: 'scratch',
    name: 'a'.repeat(100),
    connectionId: 'conn-x',
  };
  assert.equal(NP.validateNewProject(form2), null);
});

test('validateNewProject requires source_url for fork', () => {
  const form = {
    kind: 'fork',
    name: 'my-fork',
    connectionId: 'conn-x',
    sourceUrl: '',
  };
  assert.equal(NP.validateNewProject(form), 'tab.chat.code.err.source_url_required');
});

test('validateNewProject requires connection for scratch/fork', () => {
  const form1 = {
    kind: 'scratch',
    name: 'proj',
    connectionId: '',
  };
  assert.equal(NP.validateNewProject(form1), 'tab.chat.code.err.connection_required');

  const form2 = {
    kind: 'fork',
    name: 'fork',
    sourceUrl: 'https://example.com/repo',
    connectionId: undefined,
  };
  assert.equal(NP.validateNewProject(form2), 'tab.chat.code.err.connection_required');

  // Local doesn't require connection
  const form3 = {
    kind: 'local',
    name: 'local',
    connectionId: '',
  };
  assert.equal(NP.validateNewProject(form3), null);
});

test('validateNewProject rejects openSession with local when gitInit is false', () => {
  const form = {
    kind: 'local',
    name: 'proj',
    openSession: true,
    gitInit: false,
  };
  assert.equal(NP.validateNewProject(form), 'tab.chat.code.err.session_needs_git');

  // But it's OK if gitInit is true
  const form2 = {
    kind: 'local',
    name: 'proj',
    openSession: true,
    gitInit: true,
  };
  assert.equal(NP.validateNewProject(form2), null);

  // And OK if openSession is false
  const form3 = {
    kind: 'local',
    name: 'proj',
    openSession: false,
    gitInit: false,
  };
  assert.equal(NP.validateNewProject(form3), null);
});

test('defaultNameFromUrl extracts repo name from GitHub URLs', () => {
  assert.equal(NP.defaultNameFromUrl('https://github.com/acme/tool'), 'tool');
  assert.equal(NP.defaultNameFromUrl('https://github.com/acme/tool.git'), 'tool');
  assert.equal(NP.defaultNameFromUrl('git@github.com:acme/my-project.git'), 'my-project');
  assert.equal(NP.defaultNameFromUrl('https://forgejo.example.com/owner/repo'), 'repo');
});

test('defaultNameFromUrl handles edge cases', () => {
  assert.equal(NP.defaultNameFromUrl(''), '');
  assert.equal(NP.defaultNameFromUrl(null), '');
  assert.equal(NP.defaultNameFromUrl('no-slash'), '');
  assert.equal(NP.defaultNameFromUrl('/path'), 'path');
  assert.equal(NP.defaultNameFromUrl('https://github.com/single'), 'single');
});

test('defaultNameFromUrl with trailing slashes', () => {
  assert.equal(NP.defaultNameFromUrl('https://github.com/acme/tool/'), 'tool');
  assert.equal(NP.defaultNameFromUrl('https://github.com/acme/tool.git/'), 'tool');
});

// ── SPEC §127: space, links, done card ──

test('spaceChoices: personal first, then active work spaces', () => {
  const rows = NP.spaceChoices([
    { id: 'ws_A', kind: 'work', name: 'Progetti' },
    { id: 'personal:alice', kind: 'personal', name: '' },
    { id: 'ws_B', kind: 'work', name: 'Old', status: 'archived' },
  ]);
  assert.deepEqual(rows.map(r => r.id), ['personal:alice', 'ws_A']);
  assert.deepEqual(NP.spaceChoices(null), []);
});

test('unlinkedConnections: personal ones without a same provider+login in the space', () => {
  const mine = [{ id: 'p1', provider: 'github', login: 'Alice' }, { id: 'p2', provider: 'forgejo', login: 'alice' }];
  const space = [{ id: 'l1', provider: 'github', login: 'alice', linked: true }];
  assert.deepEqual(NP.unlinkedConnections(mine, space).map(c => c.id), ['p2']);
  assert.deepEqual(NP.unlinkedConnections(mine, []).map(c => c.id), ['p1', 'p2']);
});

test('doneView: folder path, ERI Work link, session', () => {
  const v = NP.doneView({ folder: 'scan', folder_path: '/projects/scan', project_url: '/?space=ws_A&project=pr_B',
    session_id: 'cs_1', space: { id: 'ws_A', name: 'Progetti' } });
  assert.deepEqual(v, { folder: '/projects/scan', projectUrl: '/?space=ws_A&project=pr_B', sessionId: 'cs_1', space: 'Progetti' });
  const w = NP.doneView({ folder: 'notes', project_url: 'https://evil.example/' });
  assert.equal(w.folder, 'notes');
  assert.equal(w.projectUrl, null);
  assert.equal(w.sessionId, null);
});

test('doneView: a protocol-relative URL is not a dashboard path', () => {
  assert.equal(NP.doneView({ project_url: '//evil.example/x' }).projectUrl, null);
  assert.equal(NP.doneView({ project_url: '/\\evil.example' }).projectUrl, null);
});

test('«Crea anche la mappa»: offered for a fork in a work space, with the chosen model and language', () => {
  assert.equal(NP.mapOffer({ kind: 'fork', spaceId: 'ws_1' }), true);
  assert.equal(NP.mapOffer({ kind: 'scratch', spaceId: 'ws_1' }), false);
  assert.equal(NP.mapOffer({ kind: 'fork', spaceId: 'personal:alice' }), false);
  const opts = { models: [{ id: 'local', available: true }, { id: 'cloud', available: true, label: 'Claude Haiku' }],
    default_model: 'cloud', languages: ['it', 'en', 'fr', 'es', 'de'], language: '' };
  assert.equal(NP.mapRequest({ kind: 'fork', spaceId: 'ws_1', withMap: false }, opts), null);
  assert.deepEqual(NP.mapRequest({ kind: 'fork', spaceId: 'ws_1', withMap: true }, opts, 'en'),
    { tool: 'floorplan', model: 'cloud', language: 'en' });
  assert.deepEqual(NP.mapRequest({ kind: 'fork', spaceId: 'ws_1', withMap: true, mapModel: 'local', mapLanguage: 'de' }, opts),
    { tool: 'floorplan', model: 'local', language: 'de' });
  assert.deepEqual(NP.mapRequest({ kind: 'fork', spaceId: 'ws_1', withMap: true, mapModel: 'cloud' }, null, 'it'),
    { tool: 'floorplan', model: 'local', language: 'it' });             // no Claude key: local
});
