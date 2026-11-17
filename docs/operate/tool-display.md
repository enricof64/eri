# Showing progress from an external tool (`display`)

Operator note. Any OpenAPI or MCP tool server connected to ERI can make the chat show a live
list (one row per item, with a status) instead of only text. Typical use: a media agent
(Radarr / Sonarr / Lidarr style) that requests several films, episodes or albums.

## How

Put a top-level `display` object in the tool's JSON result, next to the fields you already return:

```json
{
  "results": [ ... your usual per-item fields ... ],
  "display": {
    "type": "progress_list",
    "title": "Films",
    "summary": "1 of 3 done",
    "status": "requested",
    "items": [
      {"id": "tt0133093", "label": "The Matrix (1999)", "status": "done"},
      {"id": "tt0234215", "label": "The Matrix Reloaded", "sublabel": "downloading", "status": "downloading", "progress": 0.45},
      {"id": "tt0242653", "label": "The Matrix Revolutions", "status": "failed", "detail": "no release found on the indexers"}
    ]
  }
}
```

ERI (brain-assist) lifts it onto the tool step, the person sees it in the chat and it is kept in the
history. Keep every other field: the model reads those, not the list.

## Rules (anything else is ignored: the call never fails and nothing is shown raw)

- `type` must be `progress_list`; `items` a non-empty list (at most 100 are kept).
- Item `status` is one of `queued`, `searching`, `found`, `not_found`, `downloading`, `importing`,
  `done`, `failed`, `skipped`, `needs_action`. An unknown status is shown as `queued`.
- Item `id` is unique and stable (the request or external id): duplicates are dropped, and a status
  poll must reuse the same ids so the list updates in place.
- `label` max 120 characters (title and author/year), `sublabel` 120, `detail` 300 (put long failure
  reasons here), `title` 120, `summary` 300. `progress` is a fraction 0..1 (not a percentage).
- Text is plain: markup and control characters are removed.
- The result is read before it is truncated for the model, but keep it under 256 KB.
- The model receives the result with `display` replaced by a stub (`shown_to_person`, `summary`), so
  the list costs no context and the model should not repeat it.

## Status tools

If your server has a "status of my requests" operation, return the same `display` there: each poll
refreshes the list for the person. Map your own states to the vocabulary above; use `needs_action`
only when the person (not the model) can fix the item.
