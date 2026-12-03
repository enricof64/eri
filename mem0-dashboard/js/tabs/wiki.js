// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Knowledge → Wiki. The page of the NATIVE wiki (js/wiki/view.js, SPEC §806), exactly where the SiYuan
 * Wiki used to be. ERI Note on the web is notes only again.
 *
 * SiYuan is the legacy source: its view (`wiki-siyuan.js`) is offered as a second tab «SiYuan (legacy)»
 * only when `/v1/siyuan/status` says it is configured and answering. Without it nothing SiYuan is
 * requested at all (the old tab asked the SiYuan notebook list on every open and got a 502 while it was stopped).
 * An old SiYuan address `#wiki/<id>` still opens the legacy view when it exists; the native addresses
 * `#wp/<page>` are the wiki's own.
 */
import { escHtml } from '../ui.js';
import { t } from '../i18n.js';
import { pickMode } from './wiki-host-model.js';

let wikiView = null;
let legacy = null;

async function siyuanAvailable() {
  try {
    const r = await fetch('/api/v1/siyuan/status', { credentials: 'same-origin' });
    if (!r.ok) return false;
    const j = await r.json();
    return !!(j && j.configured && j.reachable);
  } catch { return false; }
}

async function nativeAvailable() {
  try {
    const { api } = await import('../wiki/host.js');
    await api.status();            // 404 `wiki.disabled` = the native wiki is off
    return true;
  } catch { return false; }
}

export async function init(el) {
  if (wikiView && wikiView.destroy) { try { wikiView.destroy(); } catch { /* gone */ } }
  wikiView = null; legacy = null;
  const [native, siyuan] = await Promise.all([nativeAvailable(), siyuanAvailable()]);
  if (!native && !siyuan) {
    el.innerHTML = `<div class="empty">${escHtml(t('tab.wiki.unavailable'))}</div>`;
    return;
  }
  const both = native && siyuan;
  const switchHtml = both ? `<div class="nw-switch" id="wk-switch" role="group" aria-label="${escHtml(t('nwiki.section'))}">
      <button type="button" class="btn" data-mode="native" aria-pressed="true">${escHtml(t('nwiki.switch_wiki'))}</button>
      <button type="button" class="btn" data-mode="siyuan" aria-pressed="false">${escHtml(t('tab.wiki.siyuan_legacy'))}</button></div>` : '';
  el.innerHTML = switchHtml + '<div id="wk-native" hidden></div><div id="wk-siyuan" hidden></div>';
  const nbox = el.querySelector('#wk-native');
  const sbox = el.querySelector('#wk-siyuan');
  const show = async (which) => {
    nbox.hidden = which !== 'native'; sbox.hidden = which !== 'siyuan';
    el.querySelectorAll('#wk-switch button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === which)));
    if (which === 'native' && !wikiView) {
      const m = await import('../wiki/view.js');
      wikiView = m.mountWiki(nbox, {});
    }
    if (which === 'siyuan' && !legacy) {
      legacy = await import('./wiki-siyuan.js');
      await legacy.init(sbox);
    }
  };
  const bar = el.querySelector('#wk-switch');
  if (bar) bar.onclick = (e) => { const b = e.target.closest('button[data-mode]'); if (b) show(b.dataset.mode); };
  await show(pickMode({ native, siyuan, hash: location.hash }));
}

export async function refresh() {
  const s = document.getElementById('wk-siyuan');
  if (legacy && s && !s.hidden) return legacy.refresh?.();
  return wikiView && wikiView.refresh ? wikiView.refresh() : undefined;
}
