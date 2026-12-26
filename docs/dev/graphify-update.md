# Bounded nightly code-graph updates

`scripts/graphify/update-graphs.sh` runs extraction in the coding MCP image. Install
the whole `scripts/graphify/` folder on the host (`graphify_guard.py` and `build-index.py` must sit beside the script); the script mounts the adapter
read-only into the temporary container. No service-image rebuild is required.
The adapter supports the pinned `graphifyy==0.9.92` API and refuses other versions
until its integration is reviewed.

The job holds a nonblocking `flock` on `graphify-state/update.lock` for its entire
lifetime. A duplicate invocation exits without starting another container. The
outer timeout also stops the temporary container through an EXIT trap; killing
only the Docker client would leave extraction running.

## Limits

Export overrides in the cron environment, or put them in the host configuration
file ([`host-scripts.md`](../operate/host-scripts.md)). The Compose env file
supplies the LLM key; it does not automatically export these host-script settings.
The job ends with exit 76 for the guard when a night's budget runs out before a
repository is finished: that is *partial*, not a failure, and the next night resumes.

| Setting | Default | Meaning |
|---|---:|---|
| `GRAPHIFY_JOB_SECONDS` | 5400 | Whole container lifetime, including graph publication |
| `GRAPHIFY_REPO_SECONDS` | 3000 | Per-repository semantic-call budget in seconds |
| `GRAPHIFY_API_TIMEOUT` | 90 | SDK request timeout; outer timeout bounds the full job |
| `GRAPHIFY_CALL_BUDGET` | 120 | Calls shared by all repositories in this nightly run |
| `GRAPHIFY_TOKEN_BUDGET` | 600000 | Reported input plus output tokens across the run |
| `GRAPHIFY_MAX_OUTPUT_TOKENS` | 4096 | Output cap per request |
| `GRAPHIFY_RETRY_OUTPUT_TOKENS` | 8192 | Output cap of the one retry of a fragment whose answer was cut off |
| `GRAPHIFY_REPO_CALL_SHARE` / `GRAPHIFY_FILE_CALL_SHARE` | 80 / 60 | Percent of the night's call budget one repository / one file may use |
| `GRAPHIFY_STALE_DAYS` | 14 | A partial run is an error only when the published graph is older than this |
| `GRAPHIFY_ONLY` | (empty) | Space-separated repository names: manual runs only |
| `GRAPHIFY_IMAGE` / `GRAPHIFY_IMAGE_CONTAINERS` | (empty) / `eri-mcp-coding eri-mcp eri-coding-mcp` | Exact image, or the image of the first running container listed; neither = the job fails |
| `GRAPHIFY_LLM_BASE_URL` / `GRAPHIFY_MODEL` | `LLM_BASE_URL`, else `http://host.docker.internal:8083/v1` / `local-nothink` | Endpoint as the container sees it, and model alias |
| `SB_IO_REMAP_FROM` / `SB_IO_REMAP_TO` | (empty) | Read and write under TO while the container still sees FROM paths |
| `GRAPHIFY_SLICE_CHARS` | 6000 | Maximum document fragment length |
| `GRAPHIFY_FAILURE_LIMIT` | 2 | Total attempts for the same unchanged fragment/configuration |
| `GRAPHIFY_CONSECUTIVE_LIMIT` | 5 | Consecutive unsuccessful fragments before stopping the job |

Token usage is charged after a response, so the final in-flight response can
cross the token budget; no subsequent call is started. A call in progress can
also cross the per-repository time budget. The container lifetime is bounded by
the outer timeout. A cancelled non-streaming upstream request may finish on the
model server, bounded by the per-request output cap.

## Cache and failures

Markdown is split at headings outside code fences, with bounded paragraph splits
inside large sections. No source text is rewritten or omitted. Each fragment is
extracted separately; successful results are immediately persisted atomically in
`graphify-state/fragments/`, even if another fragment later fails. Keys cover the
exact fragment prompt, canonical source path, extraction instructions, adapter
version, model, endpoint, and policy configuration. An edit to one section does
not invalidate successful unchanged sections.

Requests use JSON output mode and disable model thinking. Results must contain
the expected arrays and extracted entities; every item must refer to the source
file actually dispatched. Canonical paths are passed to Graphify so symlinked
corpora do not produce competing identities or unresolved cache paths. The
upstream dependency is not edited in place.

SDK retries and Graphify recursive retries are disabled. The adapter permits one
retry by default and stores failures across restarts. Permanent API failures
(such as invalid credentials or unsupported parameters) are suspended immediately.
After the failure limit, unchanged fragments produce no more model calls. They
remain visibly incomplete; they are never converted into a successful empty
result. A model, prompt, content or adapter change creates a new key. For a
manual retry without such a change, remove only the corresponding failed entry
identified by the fragment hash in the log. Do not clear successful entries.

Logs live in `graphify-state/logs/<run-id>/<repo>.log`. Error records contain a
source path, a fixed diagnostic/error class and an attempt count; no API key or
HTTP request body is recorded. Repositories with incomplete extraction or cache
write errors exit unsuccessfully and keep their previously published graph.
The job reports failure through its existing cron notification wrapper. Successful
repositories can still publish their results.

## Offline validation

Run the regression tests without a model:

```bash
python3 -m unittest discover -s tests -p 'test_graphify*.py'
bash -n scripts/graphify/update-graphs.sh
```

Tests cover persistent cache hits, per-section invalidation, suspended failures,
source provenance, truncation, budgets, circuit breaking, the shell lock and
container cleanup on timeout. The deployment should also be checked with the
actual pinned Graphify image against a fake model, then with one bounded
synthetic extraction against its configured model. Do not validate by starting
a second full production extraction.
