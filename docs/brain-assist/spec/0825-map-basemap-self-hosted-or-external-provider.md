## 825. The Map tab's basemap: self-hosted by default, an external provider on request (2026-12-03, branch `map-basemap`)

**Why.** The Map tab drew the heatmap on an empty background on purpose (a third-party tile server would learn every area looked at).
The installation already runs `pmtiles` (Protomaps vector tiles, SPEC §102), so the privacy-preserving answer is a real basemap from our
own server, plus a setting for people who prefer a hosted provider.

**Kinds.** `none` (heatmap only), `self` (default while the tile service answers; vector tiles of `MAP_TILES_URL`, drawn by the vendored
protomaps-leaflet with a light/dark flavor and `name:<lang>` labels), `provider` = the administrator's `raster_url` (XYZ with `{z}/{x}/{y}`,
optional `{s}`, `{r}`, `{key}`) or `style_url` (MapLibre style JSON, lazy-loaded MapLibre GL CSP build).

**Server (`assist/map_basemap.py`, store `MAP_BASEMAP_STORE`).** `GET /v1/map/basemap` (effective mode, choices, privacy-relevant public provider
data; the form only for an administrator on a dashboard login), `PUT /v1/map/basemap/me`, `PUT|DELETE /v1/map/basemap/provider`,
`PUT /v1/map/basemap/prefs`, `POST /v1/map/basemap/test`, and the proxy `GET /v1/map/basemap/tile/{z}/{x}/{y}`, `/style`, `/p/{path}`.
The provider's key is Fernet-sealed (bound to `map-provider`) and never returned or logged. Every fetch: `netguard.vet(allowlist=False)`,
connection pinned to the vetted address, https only, configured host only, no redirects, 2 MB and 6 s caps, content-type allow-list, errors
without the URL. Fallbacks: provider missing -> self; self down -> none.

**Dashboard.** `js/tabs/map-basemap-model.js` (pure), `map-basemap.js` (Settings card), `mappa.js` (selector, privacy sentence, attribution,
fallback when no tile loads). A dedicated nginx location (identity forwarded, upstream security headers hidden); the CSP is unchanged.

**Not done.** The map artifact of the chat keeps the self-hosted tiles (bridged through the parent page, SPEC §102); an external provider there is a follow-up.
