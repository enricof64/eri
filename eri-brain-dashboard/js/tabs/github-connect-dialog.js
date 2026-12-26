// SPDX-License-Identifier: MPL-2.0
/**
 * GithubConnectDialog (SPEC §996): «Connetti GitHub» with GitHub's DEVICE FLOW.
 *
 * Shows the one-time code (with «copy»), opens github.com/login/device in a new
 * tab, then asks the server to poll (`POST /v1/github/device/{id}/poll`; the
 * server talks to GitHub and enforces its interval, this page only waits).
 * States: waiting, done (avatar + login, then the repositories link), denied,
 * expired, error. No token and no device code ever reach the browser.
 */
import { escHtml, modal, toast } from '../ui.js';
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import { deviceView } from './github-connect-model.js';

const API = '/v1/github';

/** Open the dialog; `onDone(status)` runs once GitHub is connected. */
export async function openGithubConnectDialog(onDone) {
  const bk = modal('<div data-gd></div>');
  const box = bk.querySelector('[data-gd]');
  let flow = null;
  let timer = null;
  let closed = false;
  const stop = () => { closed = true; clearTimeout(timer); };
  const close = async () => {
    stop();
    bk.remove();
    if (flow && flow.state === 'pending') {
      try { await assist(`${API}/device/${flow.flow_id}`, { method: 'DELETE', space: false }); } catch { /* expires on its own */ }
    }
  };
  new MutationObserver(() => { if (!bk.isConnected) stop(); }).observe(document.body, { childList: true });

  const draw = (d, status) => {
    const v = deviceView(d, status);
    const code = v.code
      ? `<div class="gd-code" data-gd-code style="font:600 28px/1.2 monospace;letter-spacing:.12em;margin:12px 0">${escHtml(v.code)}</div>` : '';
    const picHtml = v.avatar
      ? `<img src="${escHtml(v.avatar)}" alt="" width="40" height="40" style="border-radius:50%" referrerpolicy="no-referrer">` : '';
    const who = v.login
      ? `<div class="set-form-row" style="align-items:center">${picHtml}<span><b>${escHtml(v.name || v.login)}</b> · @${escHtml(v.login)}</span></div>` : '';
    box.innerHTML = `
      <div class="settings-title">${escHtml(t('tab.sistema.github.dialog.title'))}</div>
      <p class="settings-note">${escHtml(t(v.key, v.params))}</p>
      <div data-gd-code-slot></div><div data-gd-who></div>
      <div class="set-form-row" data-gd-actions></div>`;
    // markup built (and escaped) above: appended, not interpolated
    box.querySelector('[data-gd-code-slot]').innerHTML = code;
    box.querySelector('[data-gd-who]').innerHTML = who;
    const acts = box.querySelector('[data-gd-actions]');
    const add = (act, label, primary) => acts.insertAdjacentHTML('beforeend',
      `<button class="btn btn-sm${primary ? ' btn-primary' : ''}" data-gd-act="${escHtml(act)}">${escHtml(t(label))}</button>`);
    if (v.step === 'waiting') {
      add('open', 'tab.sistema.github.dialog.open', true);
      add('copy', 'tab.sistema.github.dialog.copy');
      add('cancel', 'tab.sistema.github.dialog.cancel');
    } else if (v.step === 'done') {
      if (status && status.install_url) {
        acts.insertAdjacentHTML('beforeend',
          `<a class="btn btn-sm btn-primary" href="${escHtml(status.install_url)}" target="_blank" rel="noopener noreferrer">${
            escHtml(t('tab.sistema.github.pick_repos'))}</a>`);
      }
      add('close', 'tab.sistema.github.dialog.close');
    } else {
      add('retry', 'tab.sistema.github.dialog.retry', true);
      add('close', 'tab.sistema.github.dialog.close');
    }
  };

  const tick = async () => {
    if (closed || !flow) return;
    try {
      const d = await assist(`${API}/device/${flow.flow_id}/poll`, { method: 'POST', space: false });
      if (closed) return;
      flow = { ...flow, ...d };
      draw(flow, d.status);
      if (d.state === 'pending') {
        timer = setTimeout(tick, Math.max(2, d.retry_in || d.interval || 5) * 1000);
      } else if (d.state === 'done') {
        toast(t('tab.sistema.github.connected', { login: (d.status && d.status.login) || '' }));
        if (onDone) onDone(d.status);
      }
    } catch (err) {
      draw({ state: 'error', error: (err && (err.code || err.message)) || '' });
    }
  };

  const start = async () => {
    stop(); closed = false;
    box.innerHTML = `<p class="settings-note">${escHtml(t('tab.sistema.github.dialog.starting'))}</p>`;
    try {
      flow = await assist(`${API}/device/start`, { method: 'POST', space: false });
    } catch (err) {
      flow = null;
      draw({ state: 'error', error: (err && (err.code || err.message)) || '' });
      return;
    }
    draw(flow);
    window.open(flow.verification_uri, '_blank', 'noopener,noreferrer');      // GitHub's own page
    timer = setTimeout(tick, Math.max(2, flow.interval || 5) * 1000);
  };

  box.onclick = async e => {
    const b = e.target.closest('[data-gd-act]');
    if (!b) return;
    const act = b.dataset.gdAct;
    if (act === 'open') window.open(flow.verification_uri, '_blank', 'noopener,noreferrer');
    else if (act === 'copy') {
      try { await navigator.clipboard.writeText(flow.user_code); toast(t('tab.sistema.github.dialog.copied')); }
      catch { /* no clipboard: the code stays visible */ }
    } else if (act === 'retry') await start();
    else await close();
  };
  await start();
}
