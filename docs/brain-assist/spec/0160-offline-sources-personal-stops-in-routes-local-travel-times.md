## 160. Offline sources: personal stops in routes, local travel times and maps for places, Kiwix cold-start timeout (2026-11-05, branch `feat/offline-sources`)

The offline add-ons (§101 Kiwix, §102 Valhalla + vector tiles, §103 Kiwix for ERI Code) were in place; a live check
through the tools found what still sent people to the public map services or failed silently:

- **«casa» and «qui» as stops.** `percorso(tappe=["casa", "Milano"])` sent the word «casa» to Nominatim («Non trovo:
  casa») and «qui» resolved to a town called *Qui* outside the loaded map. Now `percorso` and `isocrona` resolve
  personal words before any geocoder: `HOME_WORDS` («casa», «a casa», «da casa», «casa mia», «home», «maison») ->
  `here(ctx, prefer_home=True)` (`WEATHER_HOME_*`); `HERE_WORDS` («qui», «qua», «da qui», «dove sono», «la mia
  posizione», «posizione attuale», «vicino a me», «here», «me», «io») -> `here(ctx)` (phone, then Dawarich, then home;
  may raise `WaitingForPhone`, the orchestrator asks the phone and re-runs the tool, §40). The stop is **named**
  («Casa», «Posizione attuale», «Ultima posizione (…)»), never printed as coordinates, and no geocoder sees it.
  No home configured / nothing known = one line asking where they start from. In a work space (§133) personal
  words are refused: the person's position is not the space's data. The tool schemas say `"casa" = home,
  "qui" = where the user is`.
- **No measured position in a stored map** (§40.5). With `mappa=true`, a route or isochrone that starts from a
  measured position (phone, Dawarich) is answered without the map artifact, with `NO_MAP_MEASURED` saying why;
  home (configuration, not a measurement) and named places keep their map.
- **`nearby_places` travel times from the local Valhalla.** Order: `OSRM_URL` (unchanged) -> `VALHALLA_URL`
  `POST /sources_to_targets` (`valhalla.matrix_minutes`, costing `pedestrian`/`auto`, 4 s) -> the straight-line
  estimate, said as such. A target off the road graph (`time: null`) or any error = no matrix, the estimate.
- **`nearby_places(mappa=true)`**: the results as numbered pins on a `map` artifact (kind `places`, the §102
  viewer on the local tiles of `MAP_TILES_URL`). Only the places go in, never the caller's position.
- **Kiwix cold start.** The tools had no `timeout_s`, so the global `TOOL_TIMEOUT_S` (8 s) cut them, and the HTTP
  call had 10 s: the first full-text search in a large book on a spinning disk measured over 30 s (then under 2 s,
  index in the page cache). `KIWIX_TIMEOUT_S` (default 30, clamped 5-120) is the search/read timeout and the tools'
  own `timeout_s` is that + 5.

Unchanged on purpose: place names still go through `NOMINATIM_URL` (no local geocoder in the reference install;
Photon or Nominatim self-hosted is the configuration change, not code), `nearby_places` still queries
`OVERPASS_URL`. Routing to the specialist agents (§154) is unchanged: `cerca_wiki`/`leggi_wiki` and
`percorso`/`isocrona` stay with ERI (quick facts, everyday routes); agents that need them list them in their tools.

Tests: `test_valhalla.py` (casa/qui stops, no home, work space, no measured map, isochrone from home, matrix incl.
off-graph and down), `test_here_places.py` (Valhalla times + map pins without origin), `test_kiwix.py` (timeout).

