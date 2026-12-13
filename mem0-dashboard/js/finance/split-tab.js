// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Finance (web), the household's shared expenses (SPEC §920, §921): the rule, what each adult chose to share, the balance and the settle-up.
 *
 * Privacy (owner decision D4/D5): the screen can show only what the server's `HouseholdSplit` carries: a shared expense's day, amount,
 * the household's bucket and the note its payer typed. There is no field for another adult's accounts, categories or merchants, and the
 * incomes behind the proportional rule are never returned: only whether one is declared, and the resulting weights.
 * Nothing here moves money: ERI records who owes whom. Pure `renderSplit` (markup) + `createSplit` (the actions, DOM read at click time).
 */
import { escHtml } from './esc.js';

const KINDS = ['equal', 'income-proportional', 'by-category'];
const CADENCES = ['weekly', 'monthly', 'quarterly'];
const BUCKETS = ['groceries', 'home', 'utilities', 'transport', 'leisure', 'other'];
const DIS = ' disabled aria-disabled="true"';


/** The name of a bucket: the household's own word, translated when it is one of the defaults. */
export function bucketLabel(b, h) {
  return BUCKETS.includes(b) && h.has(`finance.split.bucket.${b}`) ? h.t(`finance.split.bucket.${b}`) : b;
}

function ruleCard(d, st, h) {
  const r = d.rule;
  const me = d.balance.members.find(m => m.is_me);
  const mineWaiting = r.waiting_for.includes(me && me.person);
  const statusHtml = r.agreed
    ? `<span class="fx-chip fx-chip-ok">${escHtml(h.t(r.is_default ? 'finance.split.rule.default' : 'finance.split.rule.agreed'))}</span>`
    : `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.split.rule.waiting', { names: r.waiting_for.join(', ') }))}</span>`;
  const agree = mineWaiting ? `<button type="button" class="fx-btn" data-fx-split-agree="${escHtml(String(r.rev))}">${escHtml(h.t('finance.split.rule.agree'))}</button>` : '';
  const kindsHtml = KINDS.map(k => `<label class="fx-opt"><input type="radio" name="fx-rule-kind" value="${escHtml(k)}"${r.kind === k ? ' checked' : ''}> ${escHtml(h.t(`finance.split.kind.${k}`))}</label>`).join('');
  const cadHtml = CADENCES.map(c => `<option value="${escHtml(c)}"${r.cadence === c ? ' selected' : ''}>${escHtml(h.t(`finance.cadence.${c}`))}</option>`).join('');
  const people = d.balance.members.map(m => m.person);
  const shares = `<table class="fx-tbl"><caption class="fx-muted">${escHtml(h.t('finance.split.rule.shares'))}</caption><thead><tr><th scope="col">${escHtml(h.t('finance.split.bucketname'))}</th>` +
    people.map(p => `<th scope="col">${escHtml(p)} %</th>`).join('') + '</tr></thead><tbody>' +
    r.buckets.map(b => `<tr><th scope="row">${escHtml(bucketLabel(b, h))}</th>` + people.map(p => {
      const v = r.shares[b] && r.shares[b][p] !== undefined ? r.shares[b][p] : '';
      return `<td><input class="fx-field fx-pct" type="number" min="0" max="100" step="0.01" inputmode="decimal" data-fx-pct="${escHtml(b)}|${escHtml(p)}" value="${escHtml(String(v))}" aria-label="${escHtml(bucketLabel(b, h))} ${escHtml(p)} %"></td>`;
    }).join('') + '</tr>').join('') + '</tbody></table>';
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.split.rule.title'))}</h2>${statusHtml}</div>` +
    `<p>${escHtml(h.t(`finance.split.kind.${r.kind}`))} · ${escHtml(h.t(`finance.cadence.${r.cadence}`))}</p>` +
    (d.weights ? `<p class="fx-muted">${escHtml(d.weights.map(w => `${w.person} ${h.pct(w.percent / 100, { decimals: 0 })}`).join(' · '))}</p>` : '') + agree +
    `<details><summary>${escHtml(h.t('finance.split.rule.edit'))}</summary><div class="fx-form"><div role="radiogroup" aria-label="${escHtml(h.t('finance.split.rule.title'))}">${kindsHtml}</div>` +
    `<label class="fx-lbl" for="fx-rule-cad">${escHtml(h.t('finance.split.rule.cadence'))}</label><select id="fx-rule-cad" class="fx-field">${cadHtml}</select>` +
    `<label class="fx-lbl" for="fx-rule-buckets">${escHtml(h.t('finance.split.rule.buckets'))}</label><input id="fx-rule-buckets" class="fx-field" value="${escHtml(r.buckets.join(', '))}" autocomplete="off">` +
    shares + `<p class="fx-hint">${escHtml(h.t('finance.split.rule.note'))}</p>` +
    `<button type="button" class="fx-btn" data-fx-split-save>${escHtml(h.t('finance.split.rule.propose'))}</button></div></details></section>`;
}

function incomeCard(d, h) {
  if (d.rule.kind !== 'income-proportional') return '';
  const rowsHtml = d.balance.members.map(m => `<div class="fx-row"><div class="fx-l"><span>${escHtml(m.person)}${m.is_me ? ` <span class="fx-muted">(${escHtml(h.t('finance.hh.you'))})</span>` : ''}</span></div>` +
    `<span class="fx-chip${m.income_declared ? ' fx-chip-ok' : ''}">${escHtml(h.t(m.income_declared ? 'finance.split.income.declared' : 'finance.split.income.missing'))}</span></div>`).join('');
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.split.income.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.split.income.body'))}</p>${rowsHtml}` +
    `<label class="fx-lbl" for="fx-income">${escHtml(h.t('finance.split.income.mine'))}</label><input id="fx-income" class="fx-field" type="number" min="1" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<button type="button" class="fx-btn" data-fx-split-income="set">${escHtml(h.t('finance.split.income.save'))}</button> ` +
    `<button type="button" class="fx-btn" data-fx-split-income="clear">${escHtml(h.t('finance.split.income.clear'))}</button></section>`;
}

function expensesCard(d, h, today) {
  const formHtml = `<div class="fx-form"><label class="fx-lbl" for="fx-ex-day">${escHtml(h.t('finance.split.add.day'))}</label><input id="fx-ex-day" class="fx-field" type="date" value="${escHtml(today)}">` +
    `<label class="fx-lbl" for="fx-ex-amount">${escHtml(h.t('finance.split.add.amount'))}</label><input id="fx-ex-amount" class="fx-field" type="number" min="0.01" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-ex-bucket">${escHtml(h.t('finance.split.bucketname'))}</label><select id="fx-ex-bucket" class="fx-field">` +
    d.rule.buckets.map(b => `<option value="${escHtml(b)}">${escHtml(bucketLabel(b, h))}</option>`).join('') + '</select>' +
    `<label class="fx-lbl" for="fx-ex-note">${escHtml(h.t('finance.split.add.note'))}</label><input id="fx-ex-note" class="fx-field" maxlength="80" autocomplete="off">` +
    `<p class="fx-hint">${escHtml(h.t('finance.split.add.privacy'))}</p><button type="button" class="fx-btn" data-fx-split-add>${escHtml(h.t('finance.split.add.share'))}</button></div>`;
  const listHtml = d.expenses.length
    ? d.expenses.map(e => `<div class="fx-row"><div class="fx-l"><span>${escHtml(e.note || bucketLabel(e.bucket, h))}</span><span class="fx-muted">${escHtml(e.paid_by)} · ${escHtml(h.day(e.day, 'short'))} · ${escHtml(bucketLabel(e.bucket, h))}</span></div>` +
      `<div class="fx-r"><span class="fx-num">${escHtml(h.money(e.amount, { decimals: 2 }))}</span>` +
      (e.mine ? `<button type="button" class="fx-btn" data-fx-split-del="${escHtml(String(e.id))}" aria-label="${escHtml(h.t('finance.split.add.remove'))}">${escHtml(h.t('finance.split.add.remove'))}</button>` : '') + '</div></div>').join('')
    : `<p class="fx-hint">${escHtml(h.t('finance.split.add.none'))}</p>`;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.split.add.title'))}</h2></div>${listHtml}${formHtml}</section>`;
}

function balanceCard(d, h) {
  const b = d.balance;
  const warnHtml = d.meta && d.meta.warnings && d.meta.warnings.length ? `<p class="fx-hint" role="note">${escHtml(d.meta.warnings.join(' '))}</p>` : '';
  const rowsHtml = b.members.map(m => `<div class="fx-row"><div class="fx-l"><span>${escHtml(m.person)}${m.is_me ? ` <span class="fx-muted">(${escHtml(h.t('finance.hh.you'))})</span>` : ''}</span>` +
    `<span class="fx-muted">${escHtml(h.t('finance.split.bal.paid', { amount: h.money(m.paid, { decimals: 2 }) }))}${m.owed === null ? '' : ' · ' + escHtml(h.t('finance.split.bal.owed', { amount: h.money(m.owed, { decimals: 2 }) }))}</span></div>` +
    `<span class="fx-num">${m.net === null ? escHtml(h.t('finance.split.bal.na')) : escHtml(h.money(m.net, { signed: true, decimals: 2 }))}</span></div>`).join('');
  const transferHtml = b.transfers.length
    ? b.transfers.map(x => `<p class="fx-hero-line"><b>${escHtml(h.t('finance.split.bal.transfer', { from: x.from_person, to: x.to_person, amount: h.money(x.amount, { decimals: 2 }) }))}</b></p>`).join('')
    : (b.computed ? `<p class="fx-hint">${escHtml(h.t(b.open ? 'finance.split.bal.even' : 'finance.split.bal.nothing'))}</p>` : '');
  const can = b.computed && b.open > 0 && d.rule.agreed;
  const dueHtml = b.due ? `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.split.bal.due'))}</span>` : '';
  const histHtml = d.settlements.length
    ? `<h3>${escHtml(h.t('finance.split.hist.title'))}</h3>` + d.settlements.map(s => `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.day(s.created, 'medium'))}</span>` +
      `<span class="fx-muted">${escHtml(h.t('finance.split.hist.by', { name: s.created_by, count: s.count }))}${s.transfers.length ? ' · ' + escHtml(s.transfers.map(x => `${x.from_person} → ${x.to_person} ${h.money(x.amount, { decimals: 2 })}`).join('; ')) : ''}</span></div>` +
      (s.can_reopen ? `<button type="button" class="fx-btn" data-fx-split-reopen="${escHtml(String(s.id))}">${escHtml(h.t('finance.split.hist.reopen'))}</button>` : '') + '</div>').join('')
    : '';
  return `<section class="fx-card fx-hero"><div class="fx-grp"><h2>${escHtml(h.t('finance.split.bal.title'))}</h2>${dueHtml}</div>` +
    `<p class="fx-muted">${escHtml(h.t('finance.split.bal.period', { from: h.day(b.period_start, 'short'), to: h.day(b.period_end, 'short') }))}</p>${warnHtml}${rowsHtml}${transferHtml}` +
    `<button type="button" class="fx-btn" data-fx-split-settle="${escHtml(b.id)}"${can ? '' : DIS}>${escHtml(h.t('finance.split.bal.settle'))}</button>` +
    `<p class="fx-hint">${escHtml(h.t('finance.split.bal.note'))}</p>${histHtml}</section>`;
}

/** `d` = the `HouseholdSplit`; `st.splitError` = a message to show; `today` = the day the date field starts at. */
export function renderSplit(d, st, h, today = '') {
  const errHtml = st && st.splitError ? `<p class="fx-hint" role="alert">${escHtml(st.splitError)}</p>` : '';
  return `<div class="fx-split"><div class="fx-grp"><h2>${escHtml(h.t('finance.split.title'))}</h2></div>` +
    `<p class="fx-basis">${escHtml(h.t('finance.split.privacy'))}</p>${errHtml}` + balanceCard(d, h) + expensesCard(d, h, today) + ruleCard(d, st, h) + incomeCard(d, h) + '</div>';
}

/**
 * `createSplit({ client, st, h, getData, setData, repaint, today })`: the actions behind the controls. Each is one request that answers the new
 * `HouseholdSplit`, which becomes the screen; an error is said under the title and nothing changes.
 */
export function createSplit({ client, st, h, setData, repaint, doc = (typeof document !== 'undefined' ? document : null) }) {
  const el = id => (doc ? doc.getElementById(id) : null);
  const val = id => { const e = el(id); return e ? String(e.value || '').trim() : ''; };
  async function act(method, name, body) {
    try {
      st.splitError = '';
      setData(await client.act(method, name, body));
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      st.splitError = (e && e.status === 422 && e.message) || (e && e.status === 409 && e.message) || h.t('finance.split.err.generic');
    }
    repaint();
  }
  return {
    act,
    add() {
      const amount = Number(val('fx-ex-amount').replace(',', '.'));
      if (!(amount > 0)) { st.splitError = h.t('finance.split.err.amount'); return repaint(); }
      return act('POST', 'household/common', { day: val('fx-ex-day'), amount, bucket: val('fx-ex-bucket'), note: val('fx-ex-note') });
    },
    remove: id => act('DELETE', `household/common/${Number(id)}`),
    settle: id => act('POST', 'household/split/settle', { balance_id: String(id) }),
    reopen: id => act('DELETE', `household/split/settle/${Number(id)}`),
    agree: rev => act('POST', 'household/split/settings/agree', { rev: Number(rev) }),
    income(kind) {
      if (kind === 'clear') return act('PUT', 'household/split/income', { monthly: null });
      const v = Number(val('fx-income').replace(',', '.'));
      if (!(v > 0)) { st.splitError = h.t('finance.split.err.income'); return repaint(); }
      return act('PUT', 'household/split/income', { monthly: v });
    },
    propose() {
      const kindEl = doc && doc.querySelector('input[name="fx-rule-kind"]:checked');
      const kind = kindEl ? kindEl.value : 'equal';
      const buckets = val('fx-rule-buckets').split(',').map(x => x.trim().toLowerCase()).filter(Boolean);
      const shares = {};
      if (kind === 'by-category' && doc) {
        for (const n of doc.querySelectorAll('[data-fx-pct]')) {
          const [b, p] = String(n.dataset.fxPct).split('|');
          if (n.value === '' || !buckets.includes(b)) continue;
          (shares[b] = shares[b] || {})[p] = Number(n.value);
        }
      }
      return act('PUT', 'household/split/settings', { kind, cadence: val('fx-rule-cad') || 'monthly', buckets, shares });
    },
  };
}
