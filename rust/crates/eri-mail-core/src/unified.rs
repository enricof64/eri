// SPDX-License-Identifier: MPL-2.0
//! The unified inbox over all of one person's mailboxes (contract §2.1, §2.2, §2.4): every mailbox answers its own page from
//! its conversation index, this module merges newest first and decrypts only the rows it returns. No provider is called.
//! The set of mailboxes is the person's own, from `mailboxes.json`; a request can only narrow it.

use crate::MailError;
use crate::crypto::MasterKey;
use crate::store::{ConvRow, ListFilter, OpenError, ReadStore, Snooze, VIEWS};
use crate::time::day_start;
use base64::Engine;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::path::PathBuf;

pub const MAX_LIMIT: usize = 100;
const B64: base64::engine::GeneralPurpose = base64::engine::general_purpose::URL_SAFE_NO_PAD;

#[derive(Debug, Clone)]
pub struct Chip {
    pub id: String,
    pub label: String,
    pub address: String,
    pub provider: String,
}

impl Chip {
    fn json(&self) -> Value {
        json!({"id": self.id, "label": self.label, "address": self.address, "provider": self.provider})
    }
}

pub struct Service {
    base: PathBuf,
    master: MasterKey,
    persons: BTreeMap<String, Vec<Chip>>,
    clock: Box<dyn Fn() -> i64 + Send + Sync>,
}

struct Mbx {
    chip: Chip,
    store: Result<ReadStore, &'static str>,
}

#[derive(Debug, Clone, Default)]
pub struct InboxQuery {
    pub accounts: Vec<String>,
    /// `None` = everything stored (the request said `container=`).
    pub container: Option<String>,
    pub labels: Vec<String>,
    pub unread: bool,
    pub starred: bool,
    pub has_attachment: bool,
    pub after: Option<String>,
    pub before: Option<String>,
    pub view: Option<String>,
    pub snoozed: Option<String>,
    pub counts: bool,
    pub cursor: Option<String>,
    pub limit: Option<usize>,
}

impl Service {
    /// `mailboxes_json` is the person -> chips table: `{"persons": {"erin": [{"id","label","address","provider"}]}}`.
    pub fn new(
        base: PathBuf,
        master: MasterKey,
        mailboxes_json: &str,
        clock: Box<dyn Fn() -> i64 + Send + Sync>,
    ) -> Result<Service, String> {
        let doc: Value =
            serde_json::from_str(mailboxes_json).map_err(|e| format!("mailboxes.json: {e}"))?;
        let mut persons = BTreeMap::new();
        for (p, list) in doc["persons"]
            .as_object()
            .ok_or("mailboxes.json: no persons")?
        {
            let chips = list
                .as_array()
                .ok_or("mailboxes.json: not a list")?
                .iter()
                .map(|c| Chip {
                    id: c["id"].as_str().unwrap_or("").into(),
                    label: c["label"].as_str().unwrap_or("").into(),
                    address: c["address"].as_str().unwrap_or("").into(),
                    provider: c["provider"].as_str().unwrap_or("").into(),
                })
                .collect();
            persons.insert(p.clone(), chips);
        }
        Ok(Service {
            base,
            master,
            persons,
            clock,
        })
    }

    fn mailboxes_of(&self, person: &str, only: &[String]) -> Vec<Mbx> {
        let Some(chips) = self.persons.get(person) else {
            return vec![];
        };
        chips
            .iter()
            .filter(|c| only.is_empty() || only.contains(&c.id))
            .map(|c| Mbx {
                chip: c.clone(),
                store: ReadStore::open(&self.base, &self.master, person, &c.id).map_err(
                    |e| match e {
                        OpenError::NoStore => "no_store",
                        OpenError::Unavailable | OpenError::TooOld => "store_unavailable",
                    },
                ),
            })
            .collect()
    }

    fn scope_key(person: &str, live: &[&Mbx], q: &InboxQuery, snoozed: &str) -> String {
        let mut ids: Vec<&str> = live.iter().map(|m| m.chip.id.as_str()).collect();
        ids.sort_unstable();
        let mut labels = q.labels.clone();
        labels.sort();
        let v = json!([
            person,
            ids,
            q.container,
            labels,
            q.unread,
            q.starred,
            q.has_attachment,
            q.after,
            q.before,
            q.view,
            snoozed
        ]);
        let digest = Sha256::digest(v.to_string().as_bytes());
        format!(
            "unified|{}",
            digest
                .iter()
                .take(12)
                .map(|b| format!("{b:02x}"))
                .collect::<String>()
        )
    }

    fn make_cursor(scope: &str, state: &Map<String, Value>) -> String {
        B64.encode(json!({"s": scope, "c": state}).to_string())
    }

    fn read_cursor(cursor: Option<&str>, scope: &str) -> Result<Map<String, Value>, MailError> {
        let bad = MailError::new(400, "mail.bad_cursor");
        let Some(c) = cursor.filter(|c| !c.is_empty()) else {
            return Ok(Map::new());
        };
        let raw = B64
            .decode(c.trim_end_matches('='))
            .map_err(|_| bad.clone())?;
        let d: Value = serde_json::from_slice(&raw).map_err(|_| bad.clone())?;
        if d["s"].as_str() != Some(scope) {
            return Err(bad);
        }
        d["c"].as_object().cloned().ok_or(bad)
    }

    fn pos(v: Option<&Value>) -> Option<(i64, i64)> {
        let a = v?.as_array()?;
        Some((a.first()?.as_i64()?, a.get(1)?.as_i64()?))
    }

    fn coverage(ms: &[Mbx]) -> Value {
        let per: Vec<Value> = ms
            .iter()
            .map(|m| match &m.store {
                Ok(st) => {
                    let mut d = st.coverage();
                    d["id"] = json!(m.chip.id);
                    d["included"] = json!(true);
                    d["reason"] = Value::Null;
                    d["index"] = json!({"search": st.has_fts(), "recipients": st.to_indexed()});
                    d
                }
                Err(r) => json!({"id": m.chip.id, "included": false, "reason": r}),
            })
            .collect();
        let inc: Vec<&Value> = per
            .iter()
            .filter(|p| p["included"] == json!(true))
            .collect();
        let complete = !inc.is_empty()
            && inc.iter().all(|p| p["complete"] == json!(true))
            && inc.len() == per.len();
        json!({"complete": complete, "mailboxes": per})
    }

    fn accounts(ms: &[Mbx]) -> Value {
        Value::Array(
            ms.iter()
                .map(|m| {
                    let mut c = m.chip.json();
                    c["included"] = json!(m.store.is_ok());
                    c["reason"] = m.store.as_ref().err().map_or(Value::Null, |r| json!(r));
                    c
                })
                .collect(),
        )
    }

    /// Checks the parameters the way the oracle's route does, in the same order, then the person's own mailbox set.
    fn check(
        &self,
        person: &str,
        q: &InboxQuery,
    ) -> Result<(String, Option<i64>, Option<i64>), MailError> {
        if q.view
            .as_deref()
            .is_some_and(|v| !v.is_empty() && !VIEWS.contains(&v))
        {
            return Err(MailError::new(400, "mail.bad_view"));
        }
        let snoozed = q.snoozed.clone().unwrap_or_else(|| "hide".into());
        if !["hide", "only", "include"].contains(&snoozed.as_str()) {
            return Err(MailError::new(400, "mail.bad_snoozed"));
        }
        let date = |d: &Option<String>| -> Result<Option<i64>, MailError> {
            match d.as_deref().filter(|s| !s.is_empty()) {
                None => Ok(None),
                Some(s) => day_start(s)
                    .map(Some)
                    .ok_or(MailError::new(400, "mail.bad_date")),
            }
        };
        let (after, before) = (date(&q.after)?, date(&q.before)?);
        let mine: Vec<&Chip> = self
            .persons
            .get(person)
            .map(|v| v.iter().collect())
            .unwrap_or_default();
        if q.accounts.iter().any(|a| !mine.iter().any(|c| &c.id == a)) {
            return Err(MailError::new(404, "mail.mailbox"));
        }
        Ok((snoozed, after, before))
    }

    pub fn list_inbox(&self, person: &str, q: &InboxQuery) -> Result<Value, MailError> {
        let (snoozed, after, before) = self.check(person, q)?;
        let limit = q.limit.unwrap_or(50).clamp(1, MAX_LIMIT);
        let ms = self.mailboxes_of(person, &q.accounts);
        let live: Vec<&Mbx> = ms.iter().filter(|m| m.store.is_ok()).collect();
        let scope = Self::scope_key(person, &live, q, &snoozed);
        let state = Self::read_cursor(q.cursor.as_deref(), &scope)?;
        let filter = ListFilter {
            container: q.container.clone().filter(|c| !c.is_empty()),
            labels: q.labels.clone(),
            unread: q.unread,
            starred: q.starred,
            has_att: q.has_attachment,
            after,
            before,
            view: q.view.clone().filter(|v| !v.is_empty()),
            snoozed: match snoozed.as_str() {
                "only" => Snooze::Only,
                "include" => Snooze::Include,
                _ => Snooze::Hide,
            },
            now: (self.clock)(),
        };
        let mut merged: Vec<(&Mbx, ConvRow)> = vec![];
        for m in &live {
            let st = m.store.as_ref().expect("live");
            let pos = Self::pos(state.get(&m.chip.id));
            merged.extend(
                st.list_threads(&filter, pos, limit + 1)
                    .into_iter()
                    .map(|r| (*m, r)),
            );
        }
        merged.sort_by(|a, b| {
            (-a.1.last_date, &a.0.chip.id, -a.1.crow).cmp(&(
                -b.1.last_date,
                &b.0.chip.id,
                -b.1.crow,
            ))
        });
        let more = merged.len() > limit;
        merged.truncate(limit);
        let mut nxt: Map<String, Value> = live
            .iter()
            .filter_map(|m| {
                state
                    .get(&m.chip.id)
                    .map(|v| (m.chip.id.clone(), v.clone()))
            })
            .collect();
        for (m, r) in &merged {
            nxt.insert(m.chip.id.clone(), json!([r.last_date, r.crow]));
        }
        let mut items = vec![];
        for (m, r) in &merged {
            let st = m.store.as_ref().expect("live");
            if let Some(mut it) = st
                .hydrate_threads(std::slice::from_ref(r))
                .into_iter()
                .next()
            {
                it["mailbox"] = m.chip.json();
                items.push(it);
            }
        }
        let mut out = json!({"items": items, "next_cursor": if more { Value::String(Self::make_cursor(&scope, &nxt)) } else { Value::Null },
                             "accounts": Self::accounts(&ms), "coverage": Self::coverage(&ms)});
        if q.counts {
            out["counts"] = self.counts_for(&ms, filter.container.as_deref());
        }
        Ok(out)
    }

    fn counts_for(&self, ms: &[Mbx], container: Option<&str>) -> Value {
        let now = (self.clock)();
        let mut total =
            json!({"conversations": 0, "unread": 0, "starred": 0, "snoozed": 0, "views": {}});
        let mut per = Map::new();
        for m in ms {
            let Ok(st) = &m.store else { continue };
            let c = st.thread_counts(container, now);
            for k in ["conversations", "unread", "starred", "snoozed"] {
                total[k] = json!(total[k].as_i64().unwrap_or(0) + c[k].as_i64().unwrap_or(0));
            }
            for (v, n) in c["views"].as_object().into_iter().flatten() {
                let cur = total["views"][v].as_i64().unwrap_or(0);
                total["views"][v] = json!(cur + n.as_i64().unwrap_or(0));
            }
            per.insert(m.chip.id.clone(), c);
        }
        json!({"total": total, "accounts": Value::Object(per)})
    }

    pub fn counts(&self, person: &str, container: Option<&str>) -> Value {
        let ms = self.mailboxes_of(person, &[]);
        self.counts_for(&ms, container.filter(|c| !c.is_empty()))
    }

    pub fn conversation(&self, person: &str, mailbox: &str, cid: &str) -> Result<Value, MailError> {
        let ms = self.mailboxes_of(person, &[mailbox.to_string()]);
        let not_found = MailError::new(404, "mail.not_found");
        let Some(m) = ms.first() else {
            return Err(not_found);
        };
        let Ok(st) = &m.store else {
            return Err(not_found);
        };
        let msgs = st.conversation(cid);
        if msgs.is_empty() {
            return Err(not_found);
        }
        Ok(json!({"cid": cid, "mailbox": m.chip.json(), "messages": msgs}))
    }

    /// `GET /v1/mail/senders/categories`: the pins of every indexed mailbox, one per address, sorted by address.
    pub fn pinned_senders(&self, person: &str) -> Value {
        let mut seen: BTreeMap<String, String> = BTreeMap::new();
        for m in self.mailboxes_of(person, &[]) {
            if let Ok(st) = &m.store {
                for (addr, cat) in st.pinned_senders() {
                    seen.entry(addr).or_insert(cat);
                }
            }
        }
        json!({"senders": seen.into_iter().map(|(a, c)| json!({"address": a, "category": c})).collect::<Vec<_>>()})
    }
}
