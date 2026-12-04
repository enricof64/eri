// SPDX-License-Identifier: AGPL-3.0-only
/** Settings → Connections → Mail: how e-mail prepared by ERI leaves each of the person's mailboxes (brain-assist
 *  `GET/PUT /v1/mail/send-policy`). Today the only working choice is «ask me»; «auto» is shown disabled until the server
 *  enables it (`auto_available`). Pure logic: `policyOptions`. */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';


/** The two choices of a mailbox; `auto` is selectable only when the server says so (or it is already stored). */
export function policyOptions(box, autoAvailable) {
  return [
    { id: 'confirm', disabled: false },
    { id: 'auto', disabled: !autoAvailable && box.policy !== 'auto' },
  ];
}

export async function renderMailSendPolicy(el) {
  if (!el) return;
  let doc;
  try { doc = await assist('/v1/mail/send-policy'); } catch { el.innerHTML = ''; return; }   // no mailbox / older server: no row
  const boxes = Array.isArray(doc && doc.mailboxes) ? doc.mailboxes : [];
  if (!boxes.length) { el.innerHTML = ''; return; }
  const optionsHtmlOf = b => policyOptions(b, !!doc.auto_available).map(o => {
    const label = o.id === 'auto' ? t('tab.sistema.mail.policy_auto') : t('tab.sistema.mail.policy_confirm');
    const selectedHtml = o.id === b.policy ? ' selected' : '';
    const disabledHtml = o.disabled ? ' disabled' : '';
    return `<option value="${escHtml(o.id)}"${selectedHtml}${disabledHtml}>${escHtml(label)}</option>`;
  }).join('');
  const rowsHtml = boxes.map(b => { const optsHtml = optionsHtmlOf(b); return `<label class="settings-field"><span>${escHtml(b.email || b.account)}</span>
    <select data-policy-account="${escHtml(b.account)}" aria-label="${escHtml(t('tab.sistema.mail.policy_mailbox', { email: b.email || b.account }))}">${optsHtml}</select></label>`; }).join('');
  el.innerHTML = `<h3>${escHtml(t('tab.sistema.mail.policy_title'))}</h3><div class="settings-note">${escHtml(t('tab.sistema.mail.policy_note'))}</div>${rowsHtml}`;
  el.querySelectorAll('select[data-policy-account]').forEach(sel => sel.addEventListener('change', async () => {
    const before = boxes.find(b => b.account === sel.dataset.policyAccount);
    try {
      await assist('/v1/mail/send-policy', { method: 'PUT', body: { account: sel.dataset.policyAccount, policy: sel.value } });
      before.policy = sel.value;
      toast(t('tab.sistema.mail.policy_saved'));
    } catch (e) { sel.value = before.policy; toast(errMessage(e)); }
  }));
}
