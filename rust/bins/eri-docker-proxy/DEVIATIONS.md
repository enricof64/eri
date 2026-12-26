# eri-docker-proxy: differences from code-docker-proxy, cutover and rollback

`eri-docker-proxy` is the Rust port of `code-docker-proxy` (Python). Both
proxies stand in front of the Docker socket, and both have two profiles:

- **default:** ERI Code's runner;
- **isolated** (`DOCKER_PROXY_ISOLATED=1`): the attachment sandbox.

They read the same `DOCKER_PROXY_*` variables. They take the same decisions
with the same messages, and they send the daemon the same bytes. The contract
is the golden file `shared/docker-proxy-golden/cases.jsonl`:

- 923 cases, generated from the Python proxy by `gen.py` (Python 3.14);
- covered: routes, create bodies, bind mounts, the isolated profile, the
  start-time re-check, configuration, platform profiles, and 89 raw wire
  exchanges with a scripted daemon;
- read by `code-docker-proxy/tests/test_golden.py` and by `cargo test`
  (`tests/golden.rs`).

Anything that differs and is not listed below is a bug.

## Accepted differences

| # | What | Python | Rust | Why it is acceptable |
|---|---|---|---|---|
| 1 | **Logs** | Text lines: `DENY <method> <path> -> <status> <reason>`. The reason can carry a host path. The startup line lists images, networks, bind roots | One JSON line per event (`eri-obs`): method, route template (`/containers/{x}/kill`), status, reason code (`bind_outside_roots`). The startup line counts images, networks and roots | No host path, container name or query in the logs. The client still gets the full reason in the response |
| 2 | A lone surrogate in a JSON string (`"\ud800"`) | Kept as a lone surrogate | Read as U+FFFD | Only the text of a refusal and the re-serialised `filters` change. The decision is the same. The two golden cases are tagged `deviation: lone_surrogate` |
| 3 | A create body in UTF-16/UTF-32, or UTF-8 that encodes surrogates | `json.loads` detects the encoding and validates the body | 400 `create body is not JSON` | Stricter. The docker CLI sends UTF-8, and the daemon would refuse the others anyway |
| 4 | JSON nested deeper than 1000 levels | RecursionError at a depth that depends on the stack: connection closed without an answer | Connection closed without an answer, from depth 1001 | Same outcome; the exact threshold is not specified in Python |
| 5 | A variable that does not parse (`DOCKER_PROXY_MAX_PIDS=x`), a negative socket mode | Traceback at start, exit 1 (the negative mode only at `chmod`) | One log line naming the variable, exit 2 | Fail closed in both |
| 6 | SIGTERM | `Server.wait_closed()` waits for every open connection (an attach can last), then SIGKILL after Docker's 10 s | Stop accepting, let requests in flight finish for at most `DOCKER_PROXY_DRAIN_TIMEOUT` (default 8 s), then exit 0 | A clean exit before Docker's SIGKILL |
| 7 | Creating the unix socket | `umask(0o177)` around `bind`, then chown/chmod | Bound under a temporary name, chmod/chown, then renamed into place | No window with other permissions. Same final mode and group. The Rust port has no `unsafe` code, so it cannot call `umask` |
| 8 | Health | No health check | `--health` (connects to the listen socket) and `HEALTHCHECK` in the image | There is no shell or curl in `scratch` |
| 9 | Platform profiles | Read at start from `platforms.json`, copied into the image | `apps/eri-cli/core/policy/platforms.json` compiled into the binary; `ERI_PLATFORMS_FILE` still overrides it; an unreadable override stops the start | Same data. The image cannot miss the file |
| 10 | 502 text `upstream unavailable: [Errno N] <text>` | `<text>` from glibc | `<text>` from the C library of the binary (musl in the image) | Identical for ENOENT and ECONNREFUSED (checked); another errno could word it differently |
| 11 | `DOCKER_PROXY_MAX_CONNECTIONS` of 0 or less | 0: every request waits out the slot timeout and nothing is served. Negative: error at start | Served one connection at a time | A misconfiguration in both. The Rust proxy keeps serving rather than refusing everything |
| 12 | User | The image runs as root (no `USER`), with `cap_drop: ALL` in compose | The image runs as `10001:10001`; see "User" below | The compose block chooses |

Also checked and **identical**: every message, status and decision of the
golden file, including:

- `str()`/`repr()` of values, with CPython's own Unicode tables in
  `src/pytables.rs`;
- Unicode digits in `int()` and `\d`;
- `re.IGNORECASE` equivalents (`ſ`, `ı`, `İ`, `K`);
- `isinstance(True, int)`;
- JSON `NaN`/`Infinity`, integers above 2^64, and duplicate keys;
- `parse_qsl`/`unquote`/`urlencode` byte for byte;
- the head, chunk and trailer limits;
- non-strict `realpath`.

## Measured (2026-12-19, this server, same requests, scripted daemon)

| | code-docker-proxy (Python 3.14 image) | eri-docker-proxy (Rust image) |
|---|---:|---:|
| Image | 129 MB | **0.94 MB** (`scratch`, one static binary) |
| cgroup anon at rest and after the load (`rust-bench/ram_probe.py`) | 18 MiB (the live instance: 3 MiB anon + 14 MiB swap = 18 MiB footprint) | **0 MiB** (under 1 MiB) |
| Process RssAnon / VmRSS at rest | 18.7 MiB / 28.0 MiB | **0.13 MiB / 0.93 MiB** |
| Process RssAnon / VmRSS after 5,074 parity + 1,200 timed requests | 18.7 / 28.0 MiB | 0.17 / 0.97 MiB |
| p50 / p99 `GET /_ping` (forwarded) | 0.126 / 0.383 ms | 0.063 / 0.127 ms |
| p50 / p99 create (validated, forwarded) | 0.252 / 0.507 ms | 0.104 / 0.172 ms |
| p50 / p99 kill (label check + forward) | 0.196 / 0.541 ms | 0.117 / 0.385 ms |
| p50 / p99 refused (`exec`) | 0.087 / 0.274 ms | 0.015 / 0.067 ms |
| Parity | two runs of 5,074 requests (seeds 7 and 11): 0 differences in answers or upstream bytes | |

- **How it was measured:** `parity/shadow.py --dir … --fuzz 5000 --bench 300`
  with `compose.shadow.yml`, and `ram_probe.py` on the two containers.
- **Requests:**
  - the golden wire cases;
  - 5,000 seeded mutations of real create bodies and request targets;
  - then 300 timed requests per kind and proxy.
- **Measurement noise:** latency includes the scripted Python daemon of the
  harness, on a shared, busy host. Read it as "no regression", not as a
  speed-up that matters: the proxy is never on a hot path.
- **What matters:** RAM (about −18 MiB footprint per instance; there are two
  instances) and the image (no interpreter next to the socket).

## User and permissions

- **Today.** The host socket is `root:docker 0660`. The Python image runs as
  root, without capabilities, and opens the socket as its owner.
- **The Rust image.** It runs as `10001:10001`, and its `/run/docker-proxy`
  belongs to that user, so a **fresh** named volume mounted there inherits
  the ownership.
- **Two ways to run it in front of the real socket:**
  1. **Same model as today (first cutover):** `user: "0:0"` in the compose
     block, with `cap_drop: [ALL]`, `no-new-privileges` and `read_only` as now.
     The socket the clients connect to keeps today's owner and mode, so nothing
     changes for code-runner, code-hostd or the attachment gate.
  2. **Non-root (follow-up):** `user: "10001:10001"` plus
     `group_add: ["<docker gid of the host>"]`, a recreated socket volume, and
     a socket mode that lets the client in. The attachment proxy already uses
     `666` on a volume only the gate mounts. Check each client's uid before
     switching.

## Cutover (not done in this PR) and rollback

1. **Shadow.**
   - `compose.shadow.yml` + `parity/shadow.py`, for a few days of releases;
   - the pair never sees the real socket;
   - gate: **0 differences**.
2. **Attachment proxy first** (one fixed create shape, low traffic). In
   `docker-compose.yml`, block `attachment-docker-proxy`:
   - `image: ${SB_IMAGE_PREFIX:-ghcr.io/enricof64/eri}/eri-docker-proxy:${SB_TAG:-latest}`;
   - `user: "0:0"`;
   - drop `build:`.

   Then 7 days without new 403s in the gate's logs.
3. **Then `code-docker-proxy`** in `docker-compose.code.yml`, the same way.
   - Check: `docker run` from the runner's sandbox and the self-test.
   - Check: `eri-docker-proxy` logs no `request failed` lines.
4. **Rollback (seconds).** Put the image of the block back to
   `code-docker-proxy` and remove `user:`, then `docker compose up -d <service>`.
   - The Python image keeps being built and published (`code-docker-proxy`
     stays in `.github/images.json`) for **one release** after the cutover.
   - Its removal is a separate PR, one release later, after no incidents.

## Rules for changing a rule

- **One rule, two implementations.** The Python and the Rust proxy implement
  the same policy, so the policy is frozen while both run (master plan §5.2):
  1. change `docker_proxy/rules.py` and `src/rules.rs` together;
  2. add the case to `gen.py`;
  3. regenerate with the Python of the image:
     `docker run --rm -v "$PWD":/src -w /src python:3.14.8-slim python shared/docker-proxy-golden/gen.py`.
- **CI.** Both suites read the file: `test_golden.py` (it also checks the file
  is current) and `cargo test`.
- **Unicode tables.** `src/pytables.rs` is generated by
  `tools/gen_pytables.py`. Regenerate it when the image's Python moves to a
  new Unicode version.

## The Python build in production is older than the Python on main (checked 2026-12-21)

`code-docker-proxy` is not rebuilt for every sha. The build that was running when the
live shadow was set up (`sha-b677e69`) still has the first chunked-body reader: it takes
a chunk size with `int(text, 16)` (so `0x5`, `1_0` and `+5` are sizes) and has no cap on
the number of chunks or trailers. Main's Python and the Rust proxy use a strict
`[0-9a-fA-F]{1,8}` and the caps, and answer 400 `bad chunk size` / `too many chunks`.
Against the old build the golden set shows 10 differences of 74 (all chunked bodies on
`/containers/<id>/start` and `/_ping`: 204/200 there, 400 here). Compare like with like:
`SB_TAG_PYTHON` / `SB_TAG_RUST` in `compose.shadow-live.yml` pin each side.

Do real clients send these? The only clients of both proxies are the code runner's
sandbox and the attachment worker, and both shell out to the docker CLI (`subprocess`,
`DOCKER_HOST`); the images ship `docker:27.5.1-cli`. Run against a scripted
daemon (never the real one), docker 27.5.1 (taken from the code-runner image) and the
host's 29.5.3 both send `Content-Length` for `create`, `attach`, `wait`, `start`,
`kill`, `exec` and nothing at all for `_ping`, `version`, `inspect`, `ps`; `docker cp`
is the only command that streams a body with `Transfer-Encoding: chunked`, and that
`PUT /archive` is not an allowed route. `parity/cli-requests.jsonl` holds what the CLI
sent (invented names), replayed with `--replay`: 0 differences against the production
build too. The production proxy's log cannot say more: it records only start-up, DENY
and (when `log_allowed` is on) ALLOW lines, never bodies, and an accepted request leaves
no line.
