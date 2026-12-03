# The Map tab's basemap

The Map tab (People and places, Map) draws a heatmap of GPS points and the days with photos. Under it there can be a
**basemap** (streets, water, labels). Who serves it decides what leaks: a tile server learns the area of every pan and
zoom, and on this map those are the places you actually go to. So the choice is explicit, per person, with the privacy
consequence written next to the selector.

| Choice | Where the tiles come from | Who learns what you look at |
|---|---|---|
| **None** | nowhere: only your own data is drawn | nobody |
| **Own server** (default when the tile service answers) | the `pmtiles` container of this installation | nobody outside your server |
| **External provider** | a provider an administrator configured, fetched by this server | the provider sees tile coordinates and this server's address, never yours, never your GPS points |

If the tile service is down, the tab falls back to the no-basemap view with a one-line notice; the heatmap always stays.

## Own server (self-hosted)

Needs one thing: a **PMTiles extract of the Protomaps basemap** served by `pmtiles serve`, and `MAP_TILES_URL` pointing
at it (the same variable the route maps of the chat use, SPEC section 102):

```
MAP_TILES_URL=http://pmtiles:8080/<region>/{z}/{x}/{y}.mvt
```

The dashboard draws the vector tiles in the browser (protomaps-leaflet, vendored), with a light and a dark style that
follow the theme and labels in the interface language (`name:it`, `name:en`, ...; where OpenStreetMap has no such tag the local
name is shown). The tiles pass through `GET /assist/v1/map/tiles/{z}/{x}/{y}.mvt`, a dashboard location that forwards no
cookie and no identity (public OpenStreetMap data), so nothing about who is looking travels with the request.
The extract stops at zoom 15; deeper zooms are upscaled.

### Getting or refreshing the extract

Nothing here downloads for you. On the host, with the `pmtiles` CLI (https://github.com/protomaps/go-pmtiles) and a recent Protomaps
daily build (https://maps.protomaps.com/builds/):

```
pmtiles extract https://build.protomaps.com/<YYYYMMDD>.pmtiles <region>.pmtiles --bbox=<west>,<south>,<east>,<north> --maxzoom=15
```

`--bbox` is the region you move in (longitude/latitude, west south east north); `--maxzoom=15` matches what the dashboard
uses. Put the file in the folder mounted read-only by the `pmtiles` container and restart it.

**Disk size** grows with the area, not with zoom alone: a city region is a few hundred MB; two large countries at zoom 15 are
about 18 GB (a real two-country extract built in 2026 weighs 18.2 GB, 5.8 million addressed tiles). The extract
is a snapshot: re-run it every few months if streets matter to you. The tile format must be **vector (MVT)** in Protomaps basemap
schema v4 (`pmtiles show <file>` prints `tile type: mvt` and the schema version); a raster archive cannot be used by the own-server basemap.

### Attribution (required)

The map data is OpenStreetMap, the basemap is Protomaps. The licence requires the credit to stay visible: the Map tab shows
**"(c) OpenStreetMap contributors" (linked to https://www.openstreetmap.org/copyright) and "Protomaps"** in the corner of the
map. OpenStreetMap data is under the ODbL. Do not hide that line.

## External provider (administrators)

Settings, My connections, "Map: basemap". Only an administrator signed in on the dashboard can set it (never with a token).

| Field | Meaning |
|---|---|
| Kind | **Raster tiles** (an XYZ URL) or **Vector style** (a MapLibre style JSON URL) |
| URL | `https` only. Raster: `https://{s}.tiles.example.net/{z}/{x}/{y}.png?key={key}` needs `{z}`, `{x}`, `{y}` once each; optional `{s}` (only as the first host label; this server uses `a`), `{r}` (retina, becomes empty) and `{key}`. Style: the style JSON URL, `{key}` only |
| API key | stored encrypted on the server (needs `MCP_SECRET_KEY` / `MCP_SECRET_KEY_FILE`), never returned, never sent to the browser. If the URL has no `{key}`, the key is appended as the query parameter named in "Key parameter name" (default `key`) |
| Attribution | **Required.** The provider's credit text, shown on the map. Plain text |
| Max zoom | 1 to 22 |
| Default / may people choose | what people who did not choose get, and whether people may choose at all |
| Load a sample tile | fetches one tile (or the style) through the saved settings and says whether it worked, without showing the URL or the key |

### How it stays private and safe

- The browser never talks to the provider. It asks this installation (`/assist/v1/map/basemap/...`) and brain-assist fetches the
  tile with the key. So the key is not in the page, in a URL, in a log, or in a response; and the page's Content-Security-Policy
  (`img-src` / `connect-src` `'self'`, `worker-src 'self'`) is **not widened** for any provider.
- Only the configured host can be reached. The host must resolve to public addresses only (no private, loopback, link-local,
  cloud-metadata or CGNAT address, checked when saving and again on every request, and the connection goes to the vetted
  address), redirects are never followed, answers are capped (2 MB) and timed out (6 s), and only image, JSON and protobuf content
  types are passed on.
- For a **style** provider the server rewrites the style so that its tiles, glyphs, sprite and TileJSON on the provider's host come back
  through the same proxy; a style that asks for a second host does not load (safe failure).
- Everyone who can sign in can use the approved provider if the administrator lets them choose it; each choice is stored per person.

Choosing an external provider means that provider receives the coordinates of the tiles you view. Read its terms: some
require an account, a quota, or forbid caching.

## Not in this page

- **Routing** is separate: the `valhalla` container serves the `percorso` / `isocrona` tools (`VALHALLA_URL`). It has its own data
  (built from OpenStreetMap extracts) and is not touched by the basemap.
- The **map artifact** of the chat (route maps) uses the self-hosted tiles through the chat page; an external provider is not offered there yet.
