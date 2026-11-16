## 102. Offline routing and road-trip maps from a local Valhalla server (2026-10-27, branch `feat/valhalla-routes`)

ERI guessed distances and driving times from memory. A local Valhalla server (tiles for the regions the
install cares about) now backs two read-only tools, and a route can be shown as a map with numbered stops.
Modules: brain-assist `tools/valhalla.py`, `maptiles.py`, the `map` artifact in `artifacts/`.

- Optional add-on, off by default: the tools are registered only when `VALHALLA_URL` is set (e.g.
  `http://valhalla:8002`); unset or empty = they do not exist and the prompt does not change. No default URL in code.
- `percorso(tappe, mezzo="auto", ordina=false, mappa=false)`: 2-20 stops, each a place name or `"lat,lon"`;
  `mezzo` ∈ auto, bici, a piedi, moto (Valhalla `auto|bicycle|pedestrian|motorcycle`, `units=km`). `/route`
  (15 s), or `/optimized_route` with `ordina` and at least 4 stops (the middle stops are reordered, first and
  last stay). Result: total km and time, one line per leg, the best order when asked; times are without traffic.
- `isocrona(luogo, minuti, mezzo="auto", mappa=false)`: `/isochrone` (20 s), 5-120 minutes (Valhalla's limit).
  Result: the farthest reach as the crow flies overall and towards N/E/S/W, and the area; the polygon stays out
  of the text and goes only into the map.
- Geocoding: `"lat,lon"` needs nothing. Place names go through the existing Nominatim helper (`osm.search`,
  `NOMINATIM_URL`, the same one `nearby_places` uses, cached 24 h): with the public default that one lookup is
  online; point `NOMINATIM_URL` at a local Nominatim to stay fully offline.
- Both in `PUBLIC_TOOLS` (no private data), at the end of `CANONICAL` (with Valhalla on, the cached prefix changes
  once). Unreachable server = one short line, the turn goes on; a Valhalla 400 becomes its short error text.
- Maps: with `mappa=true` (chat clients, recorded conversation) the tool stores a `map` artifact (§18) made only
  from server data — `{kind, title, summary, stops[{n,name,lat,lon}], line[[lon,lat]] ≤ 1500, polygon ≤ 800}`.
  `map` is not a type of the `artifact` tool: the model cannot write one, nor update it.
- The viewer page draws an offline SVG first (route line, area, numbered stops, list of stops). With tiles
  configured and where the network is allowed, it then loads MapLibre GL 5 from a pinned jsDelivr URL with SRI
  and, once the map has loaded, replaces the drawing with it (any failure keeps the drawing). The `map` CSP differs from the other types only in `script-src`/`style-src` (+ `cdn.jsdelivr.net`),
  `connect-src 'self'` and `worker-src blob:`; still `sandbox allow-scripts`, opaque origin.
- Tiles: `MAP_TILES_URL` is an upstream XYZ template (e.g. `pmtiles serve` of a Protomaps basemap,
  `http://pmtiles:8080/<tileset>/{z}/{x}/{y}.mvt`), never contacted by the clients: brain-assist proxies it at
  `GET /v1/map/tiles/{z}/{x}/{y}.mvt` (z ≤ 15, 6 s, 2 MB, empty tile = 204, cached a day). The route is
  unauthenticated on purpose: a sandboxed page cannot send the token, the data is public OpenStreetMap tiles and
  the upstream is fixed by the operator. Unset = the offline drawing only. No labels on the map (no glyph server):
  the stops are numbered markers and listed under the map.
- **Android** artifact viewer (§18.3): keeps every WebView switch of §18.3 (`blockNetworkLoads`
  included); for an artifact whose server-side type is `map` only, `shouldInterceptRequest` lets
  the app itself fetch (GET, no cookies, no token, no page headers, no redirects, size-capped)
  exactly the two pinned MapLibre URLs and `https://artifact.invalid/v1/map/tiles/{z}/{x}/{y}.mvt`,
  forwarded to the same path on the active profile's server (z ≤ 15, x/y in range); everything
  else stays a 403 and offline the drawing stays (`ArtifactMapNetPolicy.kt`, unit-tested).

