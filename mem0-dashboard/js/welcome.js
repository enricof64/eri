// SPDX-License-Identifier: AGPL-3.0-only
/**
 * First-run welcome on «Oggi» (#381): what ERI is, what works now and what is
 * not connected yet, the next steps, and a first chat that works with the
 * core alone (a memory, then the question about it).
 *
 * State comes from the server, never from a guess:
 *   · GET /api/v1/me/welcome          dismissed or not, per person (mem0-api welcome.py)
 *   · GET /api/v1/health/services     the core services (shared cache in app.js)
 *   · GET /api/v1/users/<u>/services  the person's connected modules
 * The rules are pure, in welcome-model.js. «Got it» stores the dismissal with
 * PUT /api/v1/me/welcome, so it does not come back on another browser.
 *
 * The suggestion buttons carry `data-ask`: oggi.js's click handler already
 * sends those to the dock, the same path as the brief's prompt chips.
 */
import { api, errMessage } from './api.js';
import { escHtml, toast, icon } from './ui.js';
import { t } from './i18n.js';
import { welcomeState, shouldShow } from './welcome-model.js';
import { showFirstRun, warningKey } from './tabs/import-ai-model.js';
import { offerInterview, showResume } from './tabs/interview-model.js';
import { assist } from './chat/client.js';

const CORE_ICON = { ok: 'check_circle', down: 'warning', unknown: 'help' };
const PROVIDED_ICON = { linked: 'check_circle', missing: 'radio_button_unchecked', unknown: 'help' };

/**
 * Fill `slot` with the welcome card, or leave it empty. `user` is the archive
 * the page shows (app.js `state.user`); `health` is app.js's brainHealth().
 * `go(section)` opens a section of Settings.
 */
export async function mountWelcome(slot, { user, health, go }) {
  if (!slot) return;
  let pref = null;
  try { pref = await api('/v1/me/welcome', { space: false }); } catch { pref = null; }
  // SPEC §220: an empty brain gets the import card, even after the welcome was dismissed
  const onb = await api('/v1/me/onboarding', { space: false }).catch(() => null);
  const first = showFirstRun(onb);
  const ostat = first ? await assist('/v1/onboarding/status', { space: false }).catch(() => null) : null;
  // SPEC §233: a started interview offers «resume» even though it may have saved memories already
  const firstHtml = first ? firstRunHtml(ostat, offerInterview(onb)) : (showResume(onb) ? resumeHtml(onb.interview) : '');
  if (!shouldShow(pref)) { slot.innerHTML = firstHtml; bind(slot, go); return; }

  const [h, services] = await Promise.all([
    Promise.resolve().then(health).catch(() => null),
    user ? api(`/v1/users/${encodeURIComponent(user)}/services`, { space: false }).catch(() => null)
         : Promise.resolve(null),
  ]);
  slot.innerHTML = firstHtml + cardHtml(welcomeState({ health: h, services }));
  bind(slot, go);
}

function bind(slot, go) {
  slot.onclick = async e => {
    const el = e.target.closest('[data-welcome]');
    if (!el) return;
    if (el.dataset.welcome === 'settings') return go(el.dataset.section);
    if (el.dataset.welcome === 'later') {
      try { await api('/v1/me/onboarding', { method: 'PUT', body: { status: 'dismissed' }, space: false }); } catch { /* shown again next time */ }
      slot.querySelector('.firstrun')?.remove();
      return;
    }
    if (el.dataset.welcome === 'dismiss') {
      const html = slot.innerHTML;
      slot.innerHTML = '';
      try {
        await api('/v1/me/welcome', { method: 'PUT', body: { dismissed: true }, space: false });
      } catch (err) {
        slot.innerHTML = html;
        toast(t('tab.oggi.welcome.dismiss_error', { message: errMessage(err) }));
      }
    }
  };
}

/** SPEC §220: the brain is empty. Says so, offers the import, and warns when chats save nothing. */
function firstRunHtml(status, interview) {
  const wkey = warningKey(status);
  const warnHtml = wkey ? `<p class="welcome-note" role="alert">${escHtml(t(wkey))}</p>` : '';
  return `
    <section class="card oggi-card welcome firstrun" aria-labelledby="firstrun-title">
      <div class="oggi-kicker">${escHtml(t('tab.oggi.welcome.firstrun.kicker'))}</div>
      <h2 id="firstrun-title" class="welcome-t">${escHtml(t('tab.oggi.welcome.firstrun.title'))}</h2>
      <p class="welcome-what">${escHtml(t('tab.oggi.welcome.firstrun.text'))}</p>
      ${warnHtml}
      <footer class="welcome-f">
        ${interview ? `<button type="button" class="btn btn--primary btn-sm" data-welcome="settings"
                data-section="interview">${escHtml(t('tab.oggi.welcome.firstrun.interview'))}</button>` : ''}
        <button type="button" class="btn${interview ? '' : ' btn--primary'} btn-sm" data-welcome="settings"
                data-section="importai">${escHtml(t('tab.oggi.welcome.firstrun.import'))}</button>
        <button type="button" class="btn btn-sm" data-welcome="later">${escHtml(t('tab.oggi.welcome.firstrun.later'))}</button>
      </footer>
    </section>`;
}

/** SPEC §233: an interview left half-way: one dismissible line, never a nag. */
function resumeHtml(iv) {
  return `
    <section class="card oggi-card welcome firstrun" aria-labelledby="resume-title">
      <h2 id="resume-title" class="welcome-t">${escHtml(t('tab.oggi.welcome.resume.title'))}</h2>
      <p class="welcome-what">${escHtml(t('tab.oggi.welcome.resume.text', { asked: Number(iv?.asked) || 0, total: Number(iv?.total) || 0 }))}</p>
      <footer class="welcome-f">
        <button type="button" class="btn btn--primary btn-sm" data-welcome="settings"
                data-section="interview">${escHtml(t('tab.oggi.welcome.resume.go'))}</button>
      </footer>
    </section>`;
}

function cardHtml(st) {
  // Built first, interpolated by name: ui-lint accepts `${xHtml}` (markup made
  // of escaped parts) but not a call with arguments.
  const coreHtml = coreRowsHtml(st.core);
  const providedHtml = providedRowsHtml(st.provided);
  const stepsHtml = stepHtml('cloud', 'connect', 'collegamenti')
    + stepHtml('add_link', 'app', 'app') + stepHtml('terminal', 'cli', 'app');
  return `
    <section class="card oggi-card welcome" aria-labelledby="welcome-title">
      <header class="welcome-h">
        <div class="welcome-id">
          <div class="oggi-kicker">${escHtml(t('tab.oggi.welcome.kicker'))}</div>
          <h2 id="welcome-title" class="welcome-t">${escHtml(t('tab.oggi.welcome.title'))}</h2>
        </div>
        <button type="button" class="icon-btn welcome-x" data-welcome="dismiss"
                aria-label="${escHtml(t('tab.oggi.welcome.dismiss_aria'))}">${icon('close', { size: 18 })}</button>
      </header>
      <p class="welcome-what">${escHtml(t('tab.oggi.welcome.what'))}</p>

      <div class="welcome-grid">
        <div>
          <h3 class="welcome-s">${escHtml(t('tab.oggi.welcome.now_title'))}</h3>
          <ul class="welcome-list">${coreHtml}</ul>
        </div>
        <div>
          <h3 class="welcome-s">${escHtml(t('tab.oggi.welcome.later_title'))}</h3>
          <ul class="welcome-list">${providedHtml}</ul>
        </div>
      </div>

      <div>
        <h3 class="welcome-s">${escHtml(t('tab.oggi.welcome.try_title'))}</h3>
        <p class="welcome-note">${escHtml(t('tab.oggi.welcome.try_text'))}</p>
        <div class="oggi-brief-chips">
          <button type="button" class="oggi-chip" data-ask="${escHtml(t('tab.oggi.welcome.try_remember'))}">1 · ${escHtml(t('tab.oggi.welcome.try_remember'))}</button>
          <button type="button" class="oggi-chip" data-ask="${escHtml(t('tab.oggi.welcome.try_recall'))}">2 · ${escHtml(t('tab.oggi.welcome.try_recall'))}</button>
        </div>
      </div>

      <div>
        <h3 class="welcome-s">${escHtml(t('tab.oggi.welcome.next_title'))}</h3>
        <ol class="welcome-steps">
          ${stepsHtml}
        </ol>
      </div>

      <footer class="welcome-f">
        <button type="button" class="btn btn-primary btn-sm" data-welcome="dismiss">${escHtml(t('tab.oggi.welcome.dismiss'))}</button>
      </footer>
    </section>`;
}

function coreRowsHtml(core) {
  return core.map(f => `
    <li class="welcome-row" data-state="${escHtml(f.state)}">
      ${icon(CORE_ICON[f.state] || 'help', { size: 18 })}
      <span class="welcome-row-t">${escHtml(t(`tab.oggi.welcome.core.${f.id}`))}</span>
      <span class="welcome-row-m">${escHtml(t(`tab.oggi.welcome.state.${f.state}`))}</span>
    </li>`).join('');
}

function providedRowsHtml(provided) {
  return provided.map(p => `
    <li class="welcome-row" data-state="${escHtml(p.state)}">
      ${icon(PROVIDED_ICON[p.state] || 'help', { size: 18 })}
      <span class="welcome-row-t">${escHtml(t(`tab.oggi.welcome.provided.${p.id}`))}</span>
      <span class="welcome-row-m">${escHtml(p.state === 'missing'
        ? t(`tab.oggi.welcome.needs.${p.id}`)
        : t(`tab.oggi.welcome.provided_state.${p.state}`))}</span>
    </li>`).join('');
}

function stepHtml(glyph, id, section) {
  return `
    <li class="welcome-step">
      ${icon(glyph, { size: 18 })}
      <span class="welcome-row-t">${escHtml(t(`tab.oggi.welcome.next.${id}`))}</span>
      <button type="button" class="btn btn-sm" data-welcome="settings"
              data-section="${escHtml(section)}">${escHtml(t(`tab.oggi.welcome.next.${id}_btn`))}</button>
    </li>`;
}
