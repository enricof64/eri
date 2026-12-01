// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { dockWide, readDock, dockValue, menuExpanded, dockShortcutLabel, isDockShortcut, DOCK_MIN_PX } from '../js/chat/layout.js';

test('docked from 1024 px, drawer below', () => {
  assert.equal(DOCK_MIN_PX, 1024);
  assert.equal(dockWide(1440), true);
  assert.equal(dockWide(1024), true);
  assert.equal(dockWide(1023), false);
  assert.equal(dockWide(390), false);
});
test('stored choice: open unless explicitly closed', () => {
  assert.equal(readDock(null), true);
  assert.equal(readDock('garbage'), true);
  assert.equal(readDock('1'), true);
  assert.equal(readDock('0'), false);
  assert.equal(readDock(dockValue(false)), false);
  assert.equal(readDock(dockValue(true)), true);
});
test('aria-expanded follows the dock when wide, the drawer when narrow', () => {
  assert.equal(menuExpanded(true, true, false), true);
  assert.equal(menuExpanded(true, false, true), false);
  assert.equal(menuExpanded(false, true, false), false);
  assert.equal(menuExpanded(false, false, true), true);
});
test('shortcut: Ctrl or Cmd plus backslash, nothing else', () => {
  assert.equal(isDockShortcut({ ctrlKey: true, key: '\\' }), true);
  assert.equal(isDockShortcut({ metaKey: true, key: '\\' }), true);
  assert.equal(isDockShortcut({ key: '\\' }), false);
  assert.equal(isDockShortcut({ ctrlKey: true, shiftKey: true, key: '\\' }), false);
  assert.equal(isDockShortcut({ ctrlKey: true, key: 'b' }), false);
  assert.equal(dockShortcutLabel(true), '⌘\\');
  assert.equal(dockShortcutLabel(false), 'Ctrl+\\');
});
