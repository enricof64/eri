// SPDX-License-Identifier: MPL-2.0
//! Wiring of `eri-mail-send` into the service. Off unless `ERI_MAIL_SEND_DIR` is set.
//!
//! Variables: `ERI_MAIL_SEND_DIR` (where `outbox.db` lives: its own directory, never a mailbox store), `ERI_MAIL_SEND_KEY_FILE`
//! (32 random bytes as 64 hex characters, mode 0600: one master secret, three subkeys by HKDF for sealing, opaque references and Message-IDs), `ERI_MAIL_SEND` (`off` default, `dry_run`, `live`: the kill switch is
//! `off`), `ERI_MAIL_SEND_MAILBOXES_FILE` (per person and mailbox: address, aliases, `send_enabled`, `undo_s` and an `smtp` block
//! whose password is read from the environment variable named by `pass_env`). This file is a stand-in for the connector registry
//! of the Brain API, which will provide the same facts; until then nothing sends unless an operator wrote this file.
//! SMTP runs over rustls (`ring` provider, web PKI roots): STARTTLS by default, implicit TLS or, for loopback only, plain text with
//! `insecure_plain`; a credential never leaves over plain text otherwise.
use eri_mail_send::clock::SystemClock;
use eri_mail_send::engine::{Config, Directory, Engine, MailboxInfo, Mode};
use eri_mail_send::outbox::Outbox;
use eri_mail_send::smtp::{Auth, SmtpConfig, SmtpSender, Tls};
use eri_mail_send::tls::RustlsConnector;
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

struct FileDirectory(HashMap<(String, String), MailboxInfo>);

impl Directory for FileDirectory {
    fn mailbox(&self, person: &str, mailbox: &str) -> Option<MailboxInfo> {
        self.0
            .get(&(person.to_string(), mailbox.to_string()))
            .cloned()
    }
}

fn load(text: &str) -> Result<FileDirectory, String> {
    let v: Value = serde_json::from_str(text)
        .map_err(|_| "the send mailboxes file is not JSON".to_string())?;
    let mut out = HashMap::new();
    for (person, boxes) in v
        .as_object()
        .ok_or("the send mailboxes file must be an object")?
    {
        for (name, b) in boxes
            .as_object()
            .ok_or("a person's mailboxes must be an object")?
        {
            let s = |k: &str| b.get(k).and_then(Value::as_str).unwrap_or("").to_string();
            let smtp = b.get("smtp").ok_or("each mailbox needs an smtp block")?;
            let sv = |k: &str| {
                smtp.get(k)
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string()
            };
            let pass = std::env::var(sv("pass_env")).unwrap_or_default();
            let tls = match sv("tls").as_str() {
                "implicit" => Tls::Implicit,
                "plain" => Tls::Plain,
                _ => Tls::StartTls,
            };
            let auth = if sv("user").is_empty() {
                Auth::None
            } else {
                Auth::Password {
                    user: sv("user"),
                    pass,
                }
            };
            let cfg = SmtpConfig {
                host: sv("host"),
                port: smtp.get("port").and_then(Value::as_u64).unwrap_or(587) as u16,
                tls,
                auth,
                helo: "eri-mail".into(),
                timeout: Duration::from_secs(30),
                insecure_plain: smtp
                    .get("insecure_plain")
                    .and_then(Value::as_bool)
                    .unwrap_or(false),
            };
            out.insert(
                (person.clone(), name.clone()),
                MailboxInfo {
                    address: s("address"),
                    aliases: b
                        .get("aliases")
                        .and_then(Value::as_array)
                        .map(|a| {
                            a.iter()
                                .filter_map(|x| x.as_str().map(str::to_string))
                                .collect()
                        })
                        .unwrap_or_default(),
                    send_enabled: b
                        .get("send_enabled")
                        .and_then(Value::as_bool)
                        .unwrap_or(false),
                    undo_s: b.get("undo_s").and_then(Value::as_i64).unwrap_or(10),
                    provider: "smtp".into(),
                    sender: Arc::new(SmtpSender::new(cfg, Arc::new(RustlsConnector::webpki()))),
                },
            );
        }
    }
    Ok(FileDirectory(out))
}

/// `Ok(None)` when sending is not configured at all.
pub fn build(env: &eri_config::Env) -> Result<Option<Arc<Engine>>, String> {
    let Some(dir) = eri_config::get(env, "ERI_MAIL_SEND_DIR") else {
        return Ok(None);
    };
    let key_hex = std::fs::read_to_string(
        eri_config::require(env, "ERI_MAIL_SEND_KEY_FILE").map_err(|e| e.to_string())?,
    )
    .map_err(|_| "the send key file cannot be read".to_string())?;
    let key: Vec<u8> = (0..key_hex.trim().len() / 2)
        .map(|i| u8::from_str_radix(&key_hex.trim()[2 * i..2 * i + 2], 16))
        .collect::<Result<_, _>>()
        .map_err(|_| "the send key file must hold 64 hex characters".to_string())?;
    let boxes = std::fs::read_to_string(
        eri_config::require(env, "ERI_MAIL_SEND_MAILBOXES_FILE").map_err(|e| e.to_string())?,
    )
    .map_err(|_| "the send mailboxes file cannot be read".to_string())?;
    let mode = match eri_config::get_or(env, "ERI_MAIL_SEND", "off").as_str() {
        "live" => Mode::Live,
        "dry_run" => Mode::DryRun,
        _ => Mode::Off,
    };
    let out = Outbox::open(&std::path::Path::new(&dir).join("outbox.db"), &key)
        .map_err(|e| e.to_string())?;
    let dir: Arc<dyn Directory> = Arc::new(load(&boxes)?);
    Ok(Some(Arc::new(Engine::new(
        out,
        dir,
        Arc::new(SystemClock),
        Config::new(&key),
        mode,
    ))))
}
