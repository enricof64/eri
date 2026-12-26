# ERI Code and the network

This page is about what an ERI Code session can reach on the internet. Back to [ERI Code](eri-code.md).

## The short version

| Regime | What the sandbox can reach |
|---|---|
| Default | only the model proxy. No internet |
| Full access, no gateway | the internet, with your approval on risky steps |
| Full access, with the **egress gateway** | only a **short list of hosts**, and nothing else |

The gateway is optional. Your administrator turns it on (`CODE_GATEWAY=1`).

## What the gateway does

- It lets `https` traffic through to hosts on its list, on port 443. Nothing else.
- It looks the name up itself. It refuses any host that points to a private or local address, and any raw IP address.
- It answers name lookups only for hosts on the list. A name cannot carry data out.
- Each session has its own token. The gateway counts bytes and refusals, warns on big uploads and cuts a session that uploads too much.

## Hosts that work by default

| Purpose | Hosts |
|---|---|
| Git forge | `github.com`, `codeload.github.com`, `objects.githubusercontent.com`, `raw.githubusercontent.com`, `release-assets.githubusercontent.com` |
| Python | `pypi.org`, `files.pythonhosted.org` |
| JavaScript | `registry.npmjs.org` |
| Rust | `crates.io`, `index.crates.io`, `static.crates.io`, `static.rust-lang.org`, `docs.rs`, `doc.rust-lang.org` |
| Go | `proxy.golang.org`, `sum.golang.org`, `go.dev`, `pkg.go.dev` |
| Java | `repo1.maven.org`, `repo.maven.apache.org`, `plugins.gradle.org`, `services.gradle.org` |
| Models | `huggingface.co`, `cdn-lfs.hf.co`, `cdn-lfs-us-1.hf.co` |
| Docs | `docs.python.org`, `nodejs.org`, `developer.mozilla.org` |

Tools that follow the proxy settings work (git, pip, npm, cargo, go, curl). A tool that ignores them finds no route.

## A host you need is blocked

Ask your administrator. They can allow it.

### For administrators: allow a host

1. Open `.env` of the ERI Code compose.
2. Add the host to `CODE_GATEWAY_ALLOW`, separated by commas:

   ```
   CODE_GATEWAY_ALLOW=docs.example.org,*.registry.example.net
   ```

   - `docs.example.org` allows that exact host.
   - `*.registry.example.net` allows its subdomains only.
3. Restart the gateway.
4. Check its log. A refusal is a `deny` line with a code, for example `host_not_allowed`.

Rules:

- Entries under domains where anyone can publish or receive data are **refused at start** and logged as `allowlist_rejected`. That
  covers paste sites, file-sharing, object storage, static hosting and chat services. Pick the project's own download host instead.
- IP addresses and one-label wildcards are refused.
- `CODE_GATEWAY_NO_DEFAULTS=1` drops the built-in list, so only your own entries apply.

Full setup and rollback: [ERI Code egress gateway](../operate/code-gateway.md).

## The Brain MCP and project sandboxes

A coding session needs the **code world**: tickets, the coding journal and the code graph. It does not need your **personal
data**: memories, documents, journal, contacts, tasks, finances.

- By default (`CODE_BRAIN_MCP_IN_SANDBOX=1`) a full-access sandbox can use the Brain MCP. The Brain MCP can read personal data.
  Text the agent reads on a web page could try to steer it there.
- An administrator can **turn it off**: set `CODE_BRAIN_MCP_IN_SANDBOX=0` on the runner. Project sandboxes then get only the
  Coding MCP. The Brain MCP is not even configured.
- For a second lock, set `CODE_EGRESS_BRAIN_REQUIRES_CLAIM=1` on the proxy. It refuses Brain MCP requests from sessions without
  the right claim.
- Sessions on the **server** project keep the Brain MCP either way, because they work outside the sandbox on purpose.
- A child agent started by the session board never gets it.

Steps and rollback: [the Brain MCP stays out of project sandboxes](../operate/code-brain-mcp.md).
