// SPDX-License-Identifier: MPL-2.0
//! Test support: build the golden stores (`shared/mail-golden/dataset.json`, invented data at `example.test`) with the Rust writer.
//! It reproduces `tests/_mailworld.py` (`env_` defaults, `World`): `message_id` defaults to `<id with ':' -> '-'@example.test>`,
//! size 1000, `to` `owner@example.test`, seen, container INBOX, dates 2026-12-01T08:00Z plus `minutes`, the mailbox label is the
//! upper-cased id and the provider is `imap`. The directory gets the `INVENTED-COPY` marker (see `schema`).

use crate::crypto::{self, MasterKey};
use crate::schema::INVENTED_MARKER;
use crate::time::day_start;
use crate::writer::{Envelope, Verdict, Writer};
use serde_json::{Value, json};
use std::path::Path;

fn strs(v: &Value) -> Vec<String> {
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default()
}

/// The envelope of one dataset message, with the defaults of `_mailworld.env_`.
pub fn envelope_of(m: &Value) -> Envelope {
    let t0 = day_start("2026-12-01").expect("a valid date") + 8 * 3600;
    let id = m["id"].as_str().unwrap_or("").to_string();
    let frm = m["from"].as_str().unwrap_or("");
    let (name, addr) = match frm.split_once(" <") {
        Some((n, a)) => (n.to_string(), a.trim_end_matches('>').to_string()),
        None => (String::new(), frm.to_string()),
    };
    let to = if m.get("to").is_some() {
        strs(&m["to"])
    } else {
        vec!["owner@example.test".to_string()]
    };
    let containers = if m.get("containers").is_some() {
        strs(&m["containers"])
    } else {
        vec!["INBOX".to_string()]
    };
    Envelope {
        message_id: format!("<{}@example.test>", id.replace(':', "-")),
        thread_id: String::new(),
        from_name: name,
        from_addr: addr,
        to,
        subject: m["subject"].as_str().unwrap_or("").into(),
        snippet: m["snippet"].as_str().unwrap_or("").into(),
        date: t0 + m["minutes"].as_i64().unwrap_or(0) * 60,
        seen: m.get("seen").and_then(Value::as_bool).unwrap_or(true),
        flagged: m.get("flagged").and_then(Value::as_bool).unwrap_or(false),
        has_attachment: m.get("att").and_then(Value::as_bool).unwrap_or(false),
        containers,
        size: 1000,
        in_reply_to: m["in_reply_to"].as_str().unwrap_or("").into(),
        references: strs(&m["references"]),
        list_id: m["list_id"].as_str().unwrap_or("").into(),
        id,
        ..Default::default()
    }
}

fn verdict_of(m: &Value) -> Option<Verdict> {
    let v = m.get("verdict")?.as_array()?;
    Some((
        v.first()?.as_str()?.into(),
        v.get(1)?.as_f64()?,
        v.get(2)?.as_str()?.into(),
        v.get(3)?.as_i64()?,
    ))
}

/// Write `<out>/store/…`, `<out>/key` and `<out>/mailboxes.json` from the dataset text. Returns nothing: the test opens them.
pub fn build_golden_stores(dataset_json: &str, out: &Path) -> Result<(), String> {
    let ds: Value = serde_json::from_str(dataset_json).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(out).map_err(|e| e.to_string())?;
    let key_text = format!(
        "{}\n",
        base64::Engine::encode(
            &base64::engine::general_purpose::URL_SAFE_NO_PAD,
            crypto::random_bytes(32).map_err(|_| "no randomness")?
        )
    );
    {
        use std::io::Write;
        use std::os::unix::fs::OpenOptionsExt;
        std::fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(out.join("key"))
            .and_then(|mut f| f.write_all(key_text.as_bytes()))
            .map_err(|e| e.to_string())?;
    }
    let master = MasterKey::from_key_text(&key_text).map_err(|_| "key")?;
    let base = out.join("store");
    let mut writers: std::collections::BTreeMap<(String, String), Writer> = Default::default();
    let mut chips = serde_json::Map::new();
    for (person, mbs) in ds["persons"].as_object().ok_or("persons")? {
        let mut list = vec![];
        for mb in mbs.as_array().ok_or("mailboxes")? {
            let id = mb.as_str().ok_or("mailbox id")?;
            let own = ds["own"][id].as_str().ok_or("own address")?.to_string();
            let w = Writer::create(&base, &master, person, id, std::slice::from_ref(&own))?;
            std::fs::write(w.dir.join(INVENTED_MARKER), b"fixture\n").map_err(|e| e.to_string())?;
            let mut chip =
                json!({"id": id, "label": id.to_uppercase(), "address": own, "provider": "imap"});
            if let Some(mode) = ds["modes"][id].as_str() {
                chip["mode"] = json!(mode); // the asked mode (`live` is listed, not read); absent = `index`
            }
            list.push(chip);
            writers.insert((person.clone(), id.to_string()), w);
        }
        chips.insert(person.clone(), Value::Array(list));
    }
    for m in ds["messages"].as_array().ok_or("messages")? {
        let key = (
            m["person"].as_str().unwrap_or("").to_string(),
            m["mailbox"].as_str().unwrap_or("").to_string(),
        );
        let w = writers.get(&key).ok_or("message for an unknown mailbox")?;
        w.upsert(&envelope_of(m), verdict_of(m).as_ref())?;
    }
    std::fs::write(
        out.join("mailboxes.json"),
        json!({"persons": chips}).to_string(),
    )
    .map_err(|e| e.to_string())
}
