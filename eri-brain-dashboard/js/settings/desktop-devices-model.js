// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of Impostazioni → Telefono e app → «Computer con ERI Desktop» (GET /v1/desktop/devices, DELETE
 * /v1/desktop/devices/{id}). No DOM, no network. A device here is a computer the person signed the desktop app in on;
 * revoking it stops it from reconnecting and closes its open session.
 */

/** A device id as the server mints it (desktops.py: `dsk_` + 12 hex). Anything else is never put in a URL. */
export const DEVICE_ID = /^dsk_[0-9a-f]{12}$/;
export const MAX_DEVICES = 5;

const secs = v => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v * 1000 : null);

/** The answer made safe to draw: online first, then the most recently seen. Times in ms or null. */
export function normalizeDevices(data) {
  const d = data && typeof data === 'object' ? data : {};
  const devices = (Array.isArray(d.devices) ? d.devices : [])
    .filter(x => x && typeof x.id === 'string' && DEVICE_ID.test(x.id))
    .map(x => ({ id: x.id, name: String(x.name || '').slice(0, 60), created: secs(x.created), lastSeen: secs(x.last_seen), online: x.online === true }))
    .sort((a, b) => (b.online - a.online) || ((b.lastSeen || b.created || 0) - (a.lastSeen || a.created || 0)));
  return { enabled: d.enabled_on_server === true, devices };
}

/** Is this one of our ids? Only such an id is ever put in a URL (the route itself is written at the call site). */
export const isDeviceId = id => DEVICE_ID.test(String(id));
