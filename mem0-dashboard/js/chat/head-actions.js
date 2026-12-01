// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Chat header: the conversation's actions (pin, files, link, move, visibility,
 * export, archive, delete). One list feeds both the icon row (wide screens)
 * and the «⋯» overflow menu (narrow screens), so no action can exist in one
 * and be missing from the other. Pure: no imports, no DOM; tested in
 * tests/chat-head.test.mjs.
 *
 * `c` is the conversation; `o.folders` = it has linked folders, `o.code` = ERI
 * Code view, `o.wm` = SC.convSpaceMeta(c) or null.
 * `t` is the i18n function (the keys stay literal so i18n-lint sees them).
 * Each entry: { act, glyph, label, pressed? }.
 */
export function headActions(c, o = {}, t = k => k) {
  if (!c) return [];
  const editable = !c.read_only && !o.code;
  const wm = o.wm;
  const out = [{ act: 'pin', glyph: 'keep', label: t(c.pinned ? 'tab.chat.unpin' : 'tab.chat.pin'), pressed: !!c.pinned }];
  if (o.folders) out.push({ act: 'chat-files', glyph: 'folder_open', label: t('tab.chat.pf.files_short') });
  if (editable) {
    out.push({ act: 'link-folder', glyph: 'link', label: t('tab.chat.pf.link_chat') });
    out.push({ act: 'move', glyph: 'folder', label: t('tab.chat.move') });
  }
  if (wm && wm.canManage && !wm.needsProject) {
    out.push({ act: 'visibility', glyph: wm.private ? 'lock' : 'group',
      label: t(wm.private ? 'tab.chat.space.make_shared' : 'tab.chat.space.make_private'), pressed: !!wm.private });
  }
  out.push({ act: 'export', glyph: 'download', label: t('tab.chat.export') });
  out.push({ act: 'archive', glyph: 'inbox', label: t(c.archived ? 'tab.chat.unarchive' : 'tab.chat.archive'), pressed: !!c.archived });
  out.push({ act: 'delete', glyph: 'delete', label: t('tab.chat.delete') });
  return out;
}
