// SPDX-License-Identifier: MPL-2.0
//! eri-docker-proxy: a restrictive Docker Engine API proxy.
//!
//! It is the only holder of the host Docker socket. Its clients (ERI Code's
//! runner, the attachment gate) talk to it through `DOCKER_HOST` and can do
//! exactly what they need to run sandboxes and nothing else: every request is
//! matched against an allowlist of endpoints, container create bodies are
//! validated field by field, and existing containers can be touched only when
//! they carry the sandbox label. Two policy profiles: the default (ERI Code:
//! bind mounts below configured roots, sandbox networks) and `isolated`
//! (DOCKER_PROXY_ISOLATED=1, the attachment sandbox: no bind mounts, network
//! none, one pinned image and command, bounded ulimits).
//!
//! It is a port of the Python `code-docker-proxy` (same variables, same
//! decisions, same messages). The two read one set of golden cases,
//! shared/docker-proxy-golden/cases.jsonl; DEVIATIONS.md lists what differs.

pub mod config;
pub mod fsx;
pub mod platform;
pub mod py;
pub mod pyjson;
#[rustfmt::skip]
mod pytables;
pub mod query;
pub mod rules;
pub mod server;
