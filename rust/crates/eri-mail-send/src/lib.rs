// SPDX-License-Identifier: MPL-2.0
//! ERI Mail sending (contract: docs/dev/eri-mail-send-contract.md).
//!
//! * [`sender`]: the `Sender` trait and the outcome table (`not_sent` vs `unknown`), the person's proof ([`sender::Authority`]).
//! * [`smtp`]: SMTP submission over any byte stream (implicit TLS or STARTTLS through a connector); [`tls`]: the rustls connector.
//! * [`gmail`]: the Gmail API sender, behind an HTTP trait; [`httpc`] is the real client for it and for JMAP (loopback-tested).
//! * [`jmap`]: the JMAP sender (`Email/import` + `EmailSubmission/set`), behind an HTTP trait; tested against a fake and, through [`httpc`], a loopback server.
//! * [`message`]: RFC 5322 building, deterministic Message-ID, recipient extraction.
//! * [`outbox`]: the durable store of cards, idempotency claims, limits and audit (its own SQLite file, sealed payloads).
//! * [`schedule`]: send-later times (IANA zone, DST-correct).
//! * [`engine`]: undo window, send later, retry with backoff, `unknown` resolution, kill switch, dry run, and the small internal
//!   interface other services call ([`engine::Engine::send_prepared`]).
//! * [`http`]: the endpoints of the contract.
//!
//! No message text, address or subject is ever put in an error, an audit row or a log line.

pub mod clock;
pub mod engine;
pub mod error;
pub mod gmail;
pub mod http;
pub mod httpc;
pub mod jmap;
pub mod message;
pub mod outbox;
pub mod schedule;
pub mod sender;
pub mod smtp;
pub mod tls;

#[cfg(test)]
mod tests;
