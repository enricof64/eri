// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Telefono e app (SPEC §182): the apps' settings that are the
 * person's choice, edited here first; the ERI apps show and edit the same values
 * through the same API (GET/PUT /v1/app/settings). The earcon pack's on/off is
 * the existing GET /v1/app/earcons + PUT /v1/app/earcons/prefs (SPEC §41).
 * What only a phone can decide (permissions, folders, per-phone switches) is
 * listed read-only, per device, as the phone last reported it.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t, d } from '../i18n.js';
import { normalizeSettings, volumePercent, parseApps, settingsPatch, deviceRows } from './app-settings-model.js';

const card = (title, inner) => '<div class="settings-section"><div class="settings-title">' + escHtml(title)
  + '</div>' + inner + '</div>';
const note = text => '<div class="settings-note">' + escHtml(text) + '</div>';
const check = (field, label, on, attr = 'data-aset') => '<div class="settings-row settings-row--center"><label class="set-inline-label">'
  + '<input type="checkbox" ' + attr + '="' + escHtml(field) + '"' + (on ? ' checked' : '') + '> ' + escHtml(label) + '</label></div>';
const tr = (key, fallback) => t(key, undefined, fallback);

function wakeHtml(v) {
  const opts = v.choices.wake_phrase.map(id => '<option value="' + escHtml(id) + '"'
    + (v.settings.wake_phrase === id ? ' selected' : '') + '>'
    + escHtml(tr(`tab.sistema.appset.wake.${id}`, id))
    + '</option>').join('');
  return card(t('tab.sistema.appset.wake.title'),
    '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="aset-wake">'
    + escHtml(t('tab.sistema.appset.wake.label')) + '</label>'
    + '<select id="aset-wake" class="search-input set-select" data-aset="wake_phrase">' + opts + '</select></div>'
    + note(t('tab.sistema.appset.wake.note')));
}

// A select of a field with fixed choices (labels: tab.sistema.appset.<group>.<field>.<value>)
function selectHtml(v, field, label, prefix) {
  const opts = v.choices[field].map(id => '<option value="' + escHtml(id) + '"' + (v.settings[field] === id ? ' selected' : '')
    + '>' + escHtml(tr(`${prefix}.${id}`, id)) + '</option>').join('');
  return '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="aset-' + field + '">'
    + escHtml(label) + '</label><select id="aset-' + field + '" class="search-input set-select" data-aset="' + field + '">'
    + opts + '</select></div>';
}

function themeHtml(v) {
  return card(t('tab.sistema.appset.theme.title'),
    selectHtml(v, 'theme', t('tab.sistema.appset.theme.label'), 'tab.sistema.appset.theme.value')
    + note(t('tab.sistema.appset.theme.note')));
}

function voiceHtml(v) {
  return card(t('tab.sistema.appset.voice.title'),
    selectHtml(v, 'voice_offline_mode', t('tab.sistema.appset.voice.mode'), 'tab.sistema.appset.voice.mode_value')
    + selectHtml(v, 'voice_offline_lang', t('tab.sistema.appset.voice.lang'), 'tab.sistema.appset.voice.lang_value')
    + check('voice_offline_wifi_only', t('tab.sistema.appset.voice.wifi_only'), v.settings.voice_offline_wifi_only)
    + note(t('tab.sistema.appset.voice.note')));
}

function chatHtml(v) {
  return card(t('tab.sistema.appset.chat.title'),
    check('chat_focus_portrait', t('tab.sistema.appset.chat.focus_portrait'), v.settings.chat_focus_portrait)
    + check('chat_focus_landscape', t('tab.sistema.appset.chat.focus_landscape'), v.settings.chat_focus_landscape)
    + check('chat_gallery_resume_last', t('tab.sistema.appset.chat.resume_last'), v.settings.chat_gallery_resume_last)
    + note(t('tab.sistema.appset.chat.note')));
}

function notesHtml(v) {
  return card(t('tab.sistema.appset.notes.title'),
    selectHtml(v, 'notes_text_size', t('tab.sistema.appset.notes.text_size'), 'tab.sistema.appset.notes.size')
    + check('notes_eri_reads', t('tab.sistema.appset.notes.eri_reads'), v.settings.notes_eri_reads)
    + check('notes_list_hidden', t('tab.sistema.appset.notes.list_hidden'), v.settings.notes_list_hidden)
    + note(t('tab.sistema.appset.notes.note')));
}

function earconsHtml(v, earcons) {
  let inner = '';
  if (earcons && earcons.available) {
    inner += check('enabled', t('tab.sistema.appset.earcons.enabled'), earcons.enabled === true, 'data-earcons');
  } else {
    inner += note(t('tab.sistema.appset.earcons.unavailable'));
  }
  const pct = volumePercent(v.settings.earcon_volume);
  inner += '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="aset-volume">'
    + escHtml(t('tab.sistema.appset.earcons.volume')) + '</label>'
    + '<input id="aset-volume" class="asp-range" type="range" min="0" max="100" step="5" value="' + pct + '" data-aset="earcon_volume">'
    + ' <span data-aset-pct>' + pct + '%</span></div>'
    + check('earcon_mute_in_dnd', t('tab.sistema.appset.earcons.mute_in_dnd'), v.settings.earcon_mute_in_dnd)
    + note(t('tab.sistema.appset.earcons.note'));
  return card(t('tab.sistema.appset.earcons.title'), inner);
}

function callsHtml(v) {
  return card(t('tab.sistema.appset.calls.title'),
    check('calls_wifi_only', t('tab.sistema.appset.calls.wifi_only'), v.settings.calls_wifi_only)
    + note(t('tab.sistema.appset.calls.note')));
}

function screenHtml(v) {
  const apps = v.settings.screen_excluded_apps;
  return card(t('tab.sistema.appset.screen.title'),
    note(t('tab.sistema.appset.screen.intro'))
    + '<div class="settings-row"><textarea class="search-input" rows="6" id="aset-apps" spellcheck="false" '
    + 'aria-label="' + escHtml(t('tab.sistema.appset.screen.title')) + '" placeholder="fr.lcl.*&#10;*keepass*">'
    + escHtml(apps.join('\n')) + '</textarea></div>'
    + note(t('tab.sistema.appset.screen.count', { n: apps.length, max: v.maxApps }))
    + '<div class="settings-row"><button class="sb-btn primary" type="button" data-aset-apps-save>'
    + escHtml(t('tab.sistema.appset.save')) + '</button></div>');
}

function valueText(x) {
  if (x === true) return t('tab.sistema.appset.devices.on');
  if (x === false) return t('tab.sistema.appset.devices.off');
  return x === null || x === undefined ? '—' : String(x);
}

function devicesHtml(v) {
  const rows = deviceRows(v.devices);
  let inner = note(t('tab.sistema.appset.devices.intro'));
  if (!rows.length) inner += note(t('tab.sistema.appset.devices.none'));
  for (const r of rows) {
    inner += '<div class="settings-row"><span class="settings-val"><strong>'
      + escHtml(r.label || t('tab.sistema.appset.devices.unnamed')) + '</strong>'
      + (r.app ? ' · ' + escHtml(r.app) : '')
      + (r.updatedAt ? ' · ' + escHtml(t('tab.sistema.appset.devices.updated', { when: d(new Date(r.updatedAt * 1000)) })) : '')
      + '<ul class="settings-note">' + r.items.map(it => '<li>' + escHtml(tr(`tab.sistema.appset.devices.key.${it.key}`, it.key))
        + ': ' + escHtml(valueText(it.value)) + '</li>').join('') + '</ul>'
      + '<button class="sb-btn" type="button" data-aset-forget="' + escHtml(r.id) + '">'
      + escHtml(t('tab.sistema.appset.devices.forget')) + '</button></span></div>';
  }
  return card(t('tab.sistema.appset.devices.title'), inner);
}

// `send` is the call itself, written at the call site (tests/assist-allowlist reads the literals)
async function save(send) {
  try {
    await send();
    toast(t('tab.sistema.appset.saved'));
  } catch (e) {
    toast(errMessage(e));
  }
}

export async function renderAppSettings(body) {
  let v;
  try {
    v = normalizeSettings(await assist('/v1/app/settings'));
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.appset.error', { message: errMessage(e) }))}</div>`;
    return;
  }
  let earcons = null;
  try { earcons = await assist('/v1/app/earcons'); } catch { /* the card says «not available» */ }

  body.innerHTML = note(t('tab.sistema.appset.intro')) + themeHtml(v) + wakeHtml(v) + earconsHtml(v, earcons)
    + voiceHtml(v) + callsHtml(v) + screenHtml(v) + chatHtml(v) + notesHtml(v) + devicesHtml(v) + '<div data-desktop-devices></div>';
  // the computers signed in with ERI Desktop: list and revoke (drawn on its own)
  import('../settings/desktop-devices.js').then(m => m.mountDesktopDevices(body.querySelector('[data-desktop-devices]'))).catch(() => {});
  const again = () => renderAppSettings(body);     // the server's view, also after a failure

  body.querySelectorAll('[data-aset]').forEach(el => {
    if (el.type === 'range') {
      el.addEventListener('input', () => { body.querySelector('[data-aset-pct]').textContent = el.value + '%'; });
    }
    el.addEventListener('change', async () => {
      const field = el.dataset.aset;
      const patch = settingsPatch(field, el.type === 'checkbox' ? el.checked : el.value);
      await save(() => assist('/v1/app/settings', { method: 'PUT', body: patch }));
      again();
    });
  });
  body.querySelector('[data-earcons]')?.addEventListener('change', async e => {
    await save(() => assist('/v1/app/earcons/prefs', { method: 'PUT', body: { enabled: e.target.checked } }));
    again();
  });
  body.querySelector('[data-aset-apps-save]')?.addEventListener('click', async () => {
    const { apps, invalid } = parseApps(body.querySelector('#aset-apps').value, v.maxApps);
    if (invalid.length) { toast(t('tab.sistema.appset.screen.invalid', { items: invalid.join(', ') })); return; }
    await save(() => assist('/v1/app/settings', { method: 'PUT', body: settingsPatch('screen_excluded_apps', apps) }));
    again();
  });
  body.querySelectorAll('[data-aset-forget]').forEach(b => b.addEventListener('click', async () => {
    try {
      await assist('/v1/app/settings/devices/' + encodeURIComponent(b.dataset.asetForget), { method: 'DELETE' });
    } catch (e) { toast(errMessage(e)); }
    again();
  }));
  // which wake word ERI listens for, and the erase of the voice data (drawn on its own)
  const voiceHost = document.createElement('div');
  body.append(voiceHost);
  import('../settings/voice-profile.js').then(m => m.mountVoiceProfile(voiceHost)).catch(() => {});
  // who of the household may ask where you are (drawn on its own)
  const locHost = document.createElement('div');
  body.append(locHost);
  import('../settings/location-sharing.js').then(m => m.mountLocationSharing(locHost)).catch(() => {});
}
