## 40. Live phone location, here(), nearby places (2026-10-13, branch `feat/live-location-nearby`)

Before: "near me" answers used the last Dawarich point (often hours old) and the weather used
the configured home. Now the phone's own GPS is asked when a tool needs to know where the
person is, with a single precedence for every tool. No Google services anywhere: the phone uses
Android's platform LocationManager, places come from OpenStreetMap.

### 40.1 Device tool `current_location` (ERI Brain Assist, ERI Chat)

Declared in `hello.device_tools` by both apps (ERI Brain appends it after the P2 tools,
ERI Chat after `set_timer`):

```json
{"name": "current_location", "description": "Posizione attuale del telefono (la chiede solo il server).",
 "parameters": {"type": "object", "properties": {"coarse": {"type": "boolean"}}}, "risk": "low"}
```

- **Never offered to the model** (`here.SERVER_ONLY_DEVICE_TOOLS`, filtered in `router.route`
  in every router mode); a call the model invents anyway is refused like any non-offered tool
  and never reaches the phone.
- Result (`action_result.result`): `{lat, lon, accuracy_m, time_ms, age_s, provider, coarse}`.
  `coarse` (asked, or only the approximate permission granted): 2 decimals (~1 km),
  `accuracy_m >= 1000`.
- Errors (`action_result.error`, stable code first, `DeviceErrors`):
  `permission_required[location]: …`, `disabled: …` (the profile's switch is off),
  `background: …` (the app is not on screen), `timeout: …`, `unavailable: …` (location off).
- Phone side (`core:assist` `PhoneLocationReader` + `AndroidLocationSource`): one-shot
  `LocationManager.getCurrentLocation` on `fused` (platform, API 31) → `gps` (precise only) →
  `network`, 5 s budget; a last-known fix younger than 15 s is used at once; on timeout the
  newest last-known fix younger than 5 min; else `timeout`. Nothing is stored, no listener stays
  registered, nothing runs in the background.
- Permission: `ACCESS_FINE_LOCATION` + `ACCESS_COARSE_LOCATION`, «only while using the app»
  (never `ACCESS_BACKGROUND_LOCATION`), asked on first use with a rationale: ERI Chat shows a
  dialog and waits for the answer (≤ 60 s); the Assist answers `permission_required` and shows
  its «Consenti: Posizione» chip (it may be over the lock screen).
- Per profile, on the phone: «Condividi la posizione con ERI quando serve» (default on;
  ERI Brain: Profili → ERI sul telefono; ERI Chat: Account). Off = `disabled`.

### 40.2 `here()` (`assist/here.py`)

One answer to "where is the caller now", used by `weather`, `location` (own position) and
`nearby_places`:

1. **phone, live**: when the session's client declares `current_location`. A tool that needs it
   raises `WaitingForPhone` (once per turn); the orchestrator collects every such call of the
   step into ONE server-side device request (`srv_…` id, like §33's `set_timer`), the turn pauses
   as for any device action, and on `action_result` the answer is stored on the turn
   (`ToolContext.here`) and every waiting tool runs again; its new result replaces the
   placeholder, so the model only sees the final result. Fixes older than 10 min are refused.
2. **last Dawarich point** of the caller's own connector, younger than `HERE_DAWARICH_MAX_AGE_H`
   (default 12); older than 30 min it is flagged as stale.
3. **home** (`WEATHER_HOME_LAT/LON/NAME`), said as such ("NON la posizione reale").

`here.describe()` tells the model the source, age, accuracy and, when the phone could not
answer, why. Prefetched tools (ids `pre*`) never ask the phone, and the router does not
prefetch `weather` without a city when the client offers `current_location`. Runs without a
session (schedules, background tasks, the morning brief) get home only. The secretary gets
nothing. `HERE_PHONE_LOCATION=0` turns step 1 off for the install.

### 40.3 Tools

- `weather`: `location` empty / "qui" / "dove sono" → `here()`; "casa" → home (no phone round
  trip); a city → as before. Open-Meteo gets the position rounded to 2 decimals; the place label
  of a phone fix is the city from Nominatim (zoom 10, same rounding).
- `location`: "dove sono?" (own, no `at`/`day`) → the live phone fix first (Photon reverse for
  the name), else the Dawarich answer as before, with the phone's reason appended. Another
  person's position never uses the phone: consent rules unchanged (§10-bis).
- **`nearby_places`** (new, `assist/tools/places.py`, at the end of CANONICAL):
  `category` (restaurant, cafe, bar, pharmacy, supermarket, fuel, ev_charging, atm, hospital,
  parking, bakery… and Italian aliases such as farmacia, pizzeria → restaurant+pizza), `cuisine`,
  `name`, `near` (a named place, Nominatim search; empty = `here()`), `radius_m` (default 1000,
  max 10000), `open_now`, `mode` (walk/drive), `limit` (default 5, max 8). Overpass QL with user
  words only as a vetted cuisine and a letters-only name. Output: our header (where the search
  was made from, source and age of the position, area from Nominatim) + a markdown table
  (name, distance and minutes, open now / closes at, type, address, map links `geo:`, OSM,
  OsmAnd, Organic Maps) inside one `wrap_untrusted("openstreetmap", …)` block.
- `opening_hours` (`assist/opening_hours.py`): a small evaluator for the common syntax
  (24/7, weekday ranges and lists, several spans, past-midnight spans, open end `+`, month
  selectors, `off`, additional rules after `,`, `PH` with the national holidays of IT, FR, DE,
  ES, CH from the place's country). Anything else (sunrise, week numbers, `Sa[1]`, `SH`, `||`,
  comments only) → unknown, shown as the raw tag: never a guessed "open".
- Travel time: straight line × 1.3 at 4.8 km/h (walk) or × 1.4 at 30 km/h (drive), marked
  "stima"; with `OSRM_URL` the OSRM table service.
- «Portami lì»: the device tool `navigate` (ERI Brain) accepts optional `lat`/`lon`
  (Waze `ll=` if installed, else `geo:lat,lon?q=lat,lon(name)` for the default maps app); in
  ERI Chat the `geo:` link of the table opens the default maps app.

### 40.4 Configuration

| Env | Default | |
|---|---|---|
| `OVERPASS_URL` | `https://overpass-api.de/api/interpreter` | self-hosted Overpass welcome |
| `NOMINATIM_URL` | `https://nominatim.openstreetmap.org` | empty = no reverse/forward geocoding |
| `OSRM_URL` | empty | travel times from OSRM instead of the estimate |
| `OSM_USER_AGENT` | `second-brain-eri/1.0 (…)` | Nominatim/Overpass usage policy |
| `NOMINATIM_EMAIL` | empty | optional contact for the public Nominatim |
| `HERE_DAWARICH_MAX_AGE_H` | 12 | older Dawarich points are not used |
| `HERE_PHONE_LOCATION` | 1 | 0 = never ask phones |

Nominatim: at most 1 request/s (process-wide lock), real User-Agent, results cached per turn
(reverse) or 24 h (a place NAME, not a position).

### 40.5 Privacy and multi-user

- Own position only; another person's still goes through `location`'s consent, audience and
  lookup log.
- The live fix lives in the turn's `ToolContext` and dies with it: not in the session, not in
  the history (the device answer is folded into the tool result, which carries place names,
  not the caller's coordinates), not in the tool log (`device:current_location` is logged with
  `{}` args and an error code only), not in any cache across turns.
- Coordinates leave the server only towards Open-Meteo (rounded), Nominatim, Overpass and OSRM
  if set; all configurable to self-hosted instances. `httpx` request logging is set to WARNING
  (it logged query strings: coordinates, and Dawarich's `api_key`).

