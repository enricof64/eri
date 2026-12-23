// SPDX-License-Identifier: MPL-2.0
//! The adapter that lets the PIM's scheduling code hand an iMIP message to ERI Mail's sender.
//!
//! It lives in a crate of its own, and no `eri-pim*` package depends on it: the data path of the PIM can never reach a mail sender
//! (`eri-pim-core/tests/no_send_paths.rs`). The process that hosts the mail layer (which owns the [`Engine`], the mailboxes and the
//! person's own send switch) builds an [`EngineOutbound`] and passes it to the scheduling service
//! (`Sched::from_env_with`). Everything the mail layer's own rules say still holds: the person's per-mailbox `send_enabled`, the
//! kill switch (`Mode::Off`), the limits, the audit, the idempotency claim.
//!
//! What this adapter adds, on top of what the scheduling gate already decided:
//! - only an iMIP message leaves through it (a `text/calendar` part whose `method` is `REQUEST`, `CANCEL` or `REPLY`), never other mail;
//! - the recipients are the envelope the scheduling code built from the event's attendees, held as the allow-list; a header the
//!   message carries beyond them (a Bcc) makes the mail layer refuse it;
//! - the envelope sender is the mailbox it leaves from;
//! - the mail layer's dry run is not a delivery: it comes back as [`SendError::Held`], never as sent;
//! - an outcome the mail layer calls `unknown` is [`SendError::Unknown`]: the ledger keeps it and nothing resends it.

use eri_mail_send::engine::{AllowList, Engine};
use eri_mail_send::error::Outcome;
use eri_mail_send::sender::Prepared;
use eri_pim_sched::outbound::{OutMessage, Outbound, SendError, SendFuture};
use std::sync::Arc;

/// An [`Outbound`] that sends through ERI Mail's [`Engine::send_prepared`].
pub struct EngineOutbound {
    engine: Arc<Engine>,
}

impl EngineOutbound {
    pub fn new(engine: Arc<Engine>) -> Self {
        EngineOutbound { engine }
    }
}

fn head_and_body(raw: &[u8]) -> (String, String) {
    let s = String::from_utf8_lossy(raw).replace("\r\n", "\n");
    match s.split_once("\n\n") {
        Some((h, b)) => (h.to_string(), b.to_string()),
        None => (s, String::new()),
    }
}

/// The header `name`, unfolded, from a header block.
fn header(head: &str, name: &str) -> Option<String> {
    let mut found: Option<String> = None;
    for l in head.split('\n') {
        if (l.starts_with(' ') || l.starts_with('\t')) && found.is_some() {
            if let Some(f) = found.as_mut() {
                f.push(' ');
                f.push_str(l.trim());
            }
            continue;
        }
        if found.is_some() {
            break;
        }
        if let Some((k, v)) = l.split_once(':')
            && k.trim().eq_ignore_ascii_case(name)
        {
            found = Some(v.trim().to_string());
        }
    }
    found
}

/// `Some(message-id with angle brackets)` when the message is an iMIP message and nothing else: a `multipart/alternative` (or the
/// calendar part alone) with a `text/calendar` part whose `method` is one the scheduling code sends.
fn imip_message_id(raw: &[u8]) -> Option<String> {
    let (head, body) = head_and_body(raw);
    let id = header(&head, "Message-ID")?;
    if !id.starts_with('<') || !id.ends_with('>') || id.len() < 4 {
        return None;
    }
    let lower = format!("{head}\n{body}").to_ascii_lowercase();
    let calendar_part = lower.contains("content-type: text/calendar");
    let method_ok = ["request", "cancel", "reply"]
        .iter()
        .any(|m| lower.contains(&format!("method={m}")));
    (calendar_part && method_ok).then_some(id)
}

impl Outbound for EngineOutbound {
    fn send<'a>(&'a self, m: &'a OutMessage) -> SendFuture<'a> {
        Box::pin(async move {
            let Some(message_id) = imip_message_id(&m.mime) else {
                return Err(SendError::Refused(
                    "not an iMIP message: only invitations leave through this door".into(),
                ));
            };
            if m.person.is_empty() || m.mailbox.is_empty() || m.envelope_to.is_empty() {
                return Err(SendError::Refused("incomplete envelope".into()));
            }
            let msg = Prepared {
                mailbox: m.mailbox.clone(),
                mail_from: m.envelope_from.clone(),
                rcpt: m.envelope_to.clone(),
                message_id,
                thread_id: String::new(),
                rfc822: m.mime.clone(),
            };
            let allow = AllowList::new(&m.envelope_to);
            match self
                .engine
                .send_prepared(&m.person, &msg, &m.idempotency_key, &allow)
                .await
            {
                Ok(r) if r.note == "dry_run" => {
                    Err(SendError::Held("the mail layer is in dry run".into()))
                }
                Ok(_) => Ok(()),
                Err(e) if e.outcome == Outcome::Unknown => {
                    Err(SendError::Unknown(e.code.to_string()))
                }
                Err(e) if e.retryable => Err(SendError::Transient(e.code.to_string())),
                // the mail layer is off (its kill switch) or the person's send switch is off: held, not failed
                Err(e) if matches!(e.code, "mail.write_disabled" | "mail.write_off") => {
                    Err(SendError::Held(e.code.to_string()))
                }
                Err(e) => Err(SendError::Refused(e.code.to_string())),
            }
        })
    }
}
