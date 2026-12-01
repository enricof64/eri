// SPDX-License-Identifier: AGPL-3.0-only
// The approval window of computer use. Bundled page of this app (never a server page). The question text is built natively from the real
// arguments of the action: it is shown with textContent, never as HTML. Two commands only: get_pending, answer_approval.
const { invoke } = window.__TAURI__.core;
const $ = id => document.getElementById(id);
const WHY = {
  level: 'Your setting asks before every action.', first_use: 'First time for this kind of action.',
  batch: 'This turn already did many actions.', rate_cap: 'Many automatic actions in the last hour.',
};
let current = null;
async function refresh() {
  let list = [];
  try { list = await invoke('get_pending'); } catch (e) { /* the window is going away */ }
  current = list[0] || null;
  $('what').textContent = current ? current.summary : '';
  $('why').textContent = current ? (WHY[current.why] || '') : '';
  $('why').hidden = !current || !WHY[current.why];
  $('day').hidden = !current || !current.remember_ok;
  $('count').hidden = list.length < 2;
  $('count').textContent = list.length > 1 ? list.length + ' requests waiting' : '';
  $('hint').textContent = 'No answer in 2 minutes counts as No. Stop any time: Ctrl+Option+Cmd+. or the menu bar item.';
}
for (const [id, decision] of [['once', 'once'], ['day', 'day'], ['deny', 'deny'], ['stop', 'stop']]) {
  $(id).addEventListener('click', async () => {
    if (!current) return;
    try { await invoke('answer_approval', { id: current.id, decision }); } catch (e) { /* already answered */ }
    refresh();
  });
}
document.addEventListener('keydown', e => { if (e.key === 'Escape' && current) { invoke('answer_approval', { id: current.id, decision: 'deny' }).then(refresh, refresh); } });
refresh();
setInterval(refresh, 500);
