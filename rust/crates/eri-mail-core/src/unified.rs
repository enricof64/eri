// SPDX-License-Identifier: MPL-2.0
//! The unified inbox over all of one person's mailboxes (contract §2.1, §2.2, §2.4): every mailbox answers its own page from
//! its conversation index, this module merges newest first and decrypts only the rows it returns. No provider is called.
//! The set of mailboxes is the person's own, from `mailboxes.json`; a request can only narrow it.

use crate::MailError;
use crate::crypto::MasterKey;
use crate::query;
use crate::store::{ConvRow, Hit, ListFilter, OpenError, ReadStore, SearchFilter, Snooze, VIEWS};
use crate::time::day_start;
use base64::Engine;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::path::PathBuf;
use unicode_normalization::UnicodeNormalization;

pub const MAX_LIMIT: usize = 100;
const B64: base64::engine::GeneralPurpose = base64::engine::general_purpose::URL_SAFE_NO_PAD;

#[derive(Debug, Clone)]
pub struct Chip {
    pub id: String,
    pub label: String,
    pub address: String,
    pub provider: String,
    /// `mailboxes.json` `mode`: `index` (default) and `full` read the store; anything else (`live`) is listed as not included,
    /// reason `live`, as the oracle does (`unified.mailboxes_of`). An archive from a file would be `full` in Python; the chip table
    /// does not carry that kind yet.
    pub mode: String,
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
                    mode: c["mode"].as_str().unwrap_or("index").into(),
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
                store: if matches!(c.mode.as_str(), "index" | "full") {
                    ReadStore::open(&self.base, &self.master, person, &c.id).map_err(|e| match e {
                        OpenError::NoStore => "no_store",
                        OpenError::Unavailable | OpenError::TooOld => "store_unavailable",
                    })
                } else {
                    Err("live")
                },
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

// ── search (contract §2.3) ───────────────────────────────────────────────────

#[derive(Debug, Clone, Default)]
pub struct SearchQuery {
    pub q: String,
    pub accounts: Vec<String>,
    /// `relevance` (default) or `date`.
    pub sort: Option<String>,
    pub unread: bool,
    pub starred: bool,
    pub has_attachment: bool,
    pub after: Option<String>,
    pub before: Option<String>,
    pub container: Option<String>,
    pub cursor: Option<String>,
    pub limit: Option<usize>,
}

fn fold(s: &str) -> String {
    s.nfkd()
        .filter(|c| unicode_normalization::char::canonical_combining_class(*c) == 0)
        .flat_map(char::to_lowercase)
        .collect()
}

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// `[start, end)` character ranges of `text` where a term matches as a word prefix, diacritics and case folded, merged and
/// ascending. Empty when folding would change the length (positions would drift). Port of `unified.highlight`.
pub fn highlight(text: &str, terms: &[String]) -> Vec<[usize; 2]> {
    if text.is_empty() || terms.is_empty() {
        return vec![];
    }
    let folded: Vec<char> = fold(text).chars().collect();
    if folded.len() != text.chars().count() {
        return vec![];
    }
    let mut spans: Vec<[usize; 2]> = vec![];
    for t in terms {
        let t: Vec<char> = fold(t).trim().chars().collect();
        if t.len() < 2 {
            continue;
        }
        let mut i = 0;
        while i + t.len() <= folded.len() {
            if folded[i..i + t.len()] == t[..] && (i == 0 || !is_word(folded[i - 1])) {
                spans.push([i, i + t.len()]);
                i += t.len();
            } else {
                i += 1;
            }
        }
    }
    spans.sort_unstable();
    let mut out: Vec<[usize; 2]> = vec![];
    for [s, e] in spans {
        match out.last_mut() {
            Some(last) if s <= last[1] => last[1] = last[1].max(e),
            _ => out.push([s, e]),
        }
    }
    out
}

impl Service {
    pub fn search(&self, person: &str, sq: &SearchQuery) -> Result<Value, MailError> {
        let sort = sq.sort.clone().unwrap_or_else(|| "relevance".into());
        if sort != "relevance" && sort != "date" {
            return Err(MailError::new(400, "mail.bad_sort"));
        }
        if sq.q.trim().is_empty() {
            return Err(MailError::new(400, "mail.empty_query"));
        }
        let date = |d: &Option<String>| -> Result<Option<i64>, MailError> {
            match d.as_deref().filter(|s| !s.is_empty()) {
                None => Ok(None),
                Some(s) => day_start(s)
                    .map(Some)
                    .ok_or(MailError::new(400, "mail.bad_date")),
            }
        };
        let (a_param, b_param) = (date(&sq.after)?, date(&sq.before)?);
        let mine = self.persons.get(person);
        if sq
            .accounts
            .iter()
            .any(|a| !mine.is_some_and(|v| v.iter().any(|c| &c.id == a)))
        {
            return Err(MailError::new(404, "mail.mailbox"));
        }
        let limit = sq.limit.unwrap_or(25).clamp(1, MAX_LIMIT);
        let pq = query::parse(&sq.q);
        let (words, senders, subjects) = query::fts_parts(&pq);
        let to_terms = query::tokens(&pq.to);
        let terms: Vec<String> = words
            .iter()
            .chain(&senders)
            .chain(&subjects)
            .chain(&to_terms)
            .cloned()
            .collect();
        let ms = self.mailboxes_of(person, &sq.accounts);
        let live: Vec<&Mbx> = ms.iter().filter(|m| m.store.is_ok()).collect();
        let container = pq
            .container
            .clone()
            .or_else(|| sq.container.clone().filter(|c| !c.is_empty()));
        let flt = SearchFilter {
            words: words.clone(),
            sender: senders.clone(),
            subject: subjects.clone(),
            to: to_terms.clone(),
            container: container.clone(),
            unread: sq.unread || pq.unread,
            starred: sq.starred || pq.starred,
            has_att: sq.has_attachment || pq.has_attachment,
            after: pq.after.as_deref().and_then(day_start).or(a_param),
            before: pq.before.as_deref().and_then(day_start).or(b_param),
            important: pq.important,
            category: pq.category.clone(),
            now: (self.clock)(),
        };
        let mut ids: Vec<&str> = live.iter().map(|m| m.chip.id.as_str()).collect();
        ids.sort_unstable();
        let scope = format!(
            "usearch|{}",
            Sha256::digest(
                json!([
                    person,
                    ids,
                    sq.q,
                    sort,
                    container,
                    flt.unread,
                    flt.starred,
                    flt.has_att,
                    flt.after,
                    flt.before,
                    flt.important,
                    flt.category
                ])
                .to_string()
                .as_bytes()
            )
            .iter()
            .take(12)
            .map(|b| format!("{b:02x}"))
            .collect::<String>()
        );
        let state = Self::read_cursor(sq.cursor.as_deref(), &scope)?;
        let mut skipped: Vec<Value> = ms
            .iter()
            .filter_map(|m| {
                m.store
                    .as_ref()
                    .err()
                    .map(|r| json!({"id": m.chip.id, "reason": r}))
            })
            .collect();
        let mut ready: Vec<&Mbx> = vec![];
        for m in &live {
            let st = m.store.as_ref().expect("live");
            if !st.has_fts() {
                skipped.push(json!({"id": m.chip.id, "reason": "no_index"}));
            } else if !to_terms.is_empty() && !st.to_indexed() {
                skipped.push(json!({"id": m.chip.id, "reason": "recipients_not_indexed"}));
            } else {
                ready.push(m);
            }
        }
        let text_mode = !terms.is_empty();
        let rel = sort == "relevance" && text_mode;
        let mut items: Vec<Value> = vec![];
        let more: bool;
        let mut nxt: Map<String, Value> = Map::new();
        if !text_mode {
            // operators only: the conversation list with the same filters, newest first, every snooze state
            let lf = ListFilter {
                container: flt.container.clone(),
                labels: vec![],
                unread: flt.unread,
                starred: flt.starred,
                has_att: flt.has_att,
                after: flt.after,
                before: flt.before,
                view: flt.category.clone(),
                snoozed: Snooze::Include,
                now: flt.now,
            };
            let mut merged: Vec<(&Mbx, ConvRow)> = vec![];
            for m in &live {
                let st = m.store.as_ref().expect("live");
                merged.extend(
                    st.list_threads(&lf, Self::pos(state.get(&m.chip.id)), limit + 1)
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
            more = merged.len() > limit;
            merged.truncate(limit);
            nxt = live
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
            for (m, r) in &merged {
                let st = m.store.as_ref().expect("live");
                if let Some(mut it) = st
                    .hydrate_threads(std::slice::from_ref(r))
                    .into_iter()
                    .next()
                {
                    it["match"] = json!({"id": it["last_id"], "subject": it["subject"], "snippet": it["snippet"], "from": it["from"], "date": it["date"]});
                    it["highlights"] = json!({"subject": [], "snippet": [], "from": []});
                    it["mailbox"] = m.chip.json();
                    items.push(it);
                }
            }
        } else {
            let mut got: Vec<(&Mbx, Hit)> = vec![];
            for m in &ready {
                let st = m.store.as_ref().expect("live");
                let hits = if rel {
                    st.search_threads(&flt, true, None, limit, 300)
                } else {
                    st.search_threads(
                        &flt,
                        false,
                        Self::pos(state.get(&m.chip.id)),
                        limit + 1,
                        300,
                    )
                };
                let hits = hits.map_err(|_| MailError::new(500, "mail.store_unavailable"))?;
                got.extend(hits.unwrap_or_default().into_iter().map(|h| (*m, h)));
            }
            let page: Vec<(&Mbx, Hit)>;
            if rel {
                let key =
                    |x: &(&Mbx, Hit)| (-x.1.score.unwrap_or(0.0), x.0.chip.id.clone(), -x.1.row);
                let cmp = |a: &(f64, String, i64), b: &(f64, String, i64)| {
                    a.0.partial_cmp(&b.0)
                        .unwrap_or(std::cmp::Ordering::Equal)
                        .then_with(|| a.1.cmp(&b.1))
                        .then_with(|| a.2.cmp(&b.2))
                };
                got.sort_by(|a, b| cmp(&key(a), &key(b)));
                if let Some(k) = state.get("k").and_then(Value::as_array) {
                    let last = (
                        -k.first().and_then(Value::as_f64).unwrap_or(0.0),
                        k.get(1).and_then(Value::as_str).unwrap_or("").to_string(),
                        -k.get(2).and_then(Value::as_i64).unwrap_or(0),
                    );
                    got.retain(|x| cmp(&key(x), &last) == std::cmp::Ordering::Greater);
                }
                more = got.len() > limit;
                got.truncate(limit);
                page = got;
                if more && let Some((m, h)) = page.last() {
                    nxt.insert("k".into(), json!([h.score, m.chip.id, h.row]));
                }
            } else {
                got.sort_by(|a, b| {
                    (-a.1.date, &a.0.chip.id, -a.1.row).cmp(&(-b.1.date, &b.0.chip.id, -b.1.row))
                });
                more = got.len() > limit;
                got.truncate(limit);
                page = got;
                nxt = ready
                    .iter()
                    .filter_map(|m| {
                        state
                            .get(&m.chip.id)
                            .map(|v| (m.chip.id.clone(), v.clone()))
                    })
                    .collect();
                for (m, h) in &page {
                    nxt.insert(m.chip.id.clone(), json!([h.date, h.row]));
                }
            }
            for (m, h) in &page {
                let st = m.store.as_ref().expect("live");
                if let Some((_, mut it)) =
                    st.hydrate_hits(std::slice::from_ref(h)).into_iter().next()
                {
                    let mt = it["match"].clone();
                    let from = mt["from"]["name"]
                        .as_str()
                        .filter(|s| !s.is_empty())
                        .or_else(|| mt["from"]["addr"].as_str())
                        .unwrap_or("")
                        .to_string();
                    it["highlights"] = json!({"subject": highlight(mt["subject"].as_str().unwrap_or(""), &terms),
                        "snippet": highlight(mt["snippet"].as_str().unwrap_or(""), &terms), "from": highlight(&from, &terms)});
                    it["mailbox"] = m.chip.json();
                    items.push(it);
                }
            }
        }
        Ok(json!({"items": items,
            "next_cursor": if more && !nxt.is_empty() { Value::String(Self::make_cursor(&scope, &nxt)) } else { Value::Null },
            "mode": if text_mode { "text" } else { "filter" }, "sort": if rel { "relevance" } else { "date" },
            "skipped": skipped, "coverage": Self::coverage(&ms), "semantic": {"available": false, "used": false},
            "query": {"terms": terms.len()}}))
    }

    /// `PUT /senders/categories`: pin (or with `None` unpin) in every mailbox of the person that has a store. Answers how many.
    pub fn pin_sender(
        &self,
        person: &str,
        address: &str,
        category: Option<&str>,
    ) -> Result<usize, MailError> {
        if category.is_some_and(|c| {
            ![
                "people",
                "transactional",
                "notification",
                "newsletter",
                "promo",
                "spam",
                "unknown",
            ]
            .contains(&c)
        }) {
            return Err(MailError::new(400, "mail.bad_category"));
        }
        if !address.contains('@') {
            return Err(MailError::new(400, "mail.bad_address"));
        }
        // All or none: every store opens its write transaction first (in the order of the person's chips), the pin is applied
        // to each, and only then does the first COMMIT happen. Any failure before that rolls every store back. SQLite has no
        // commit across files: a crash or I/O error BETWEEN two COMMITs can still leave a pin on one mailbox only (the write is
        // idempotent, so repeating the request completes it).
        let mut txs = Vec::new();
        for m in self.mailboxes_of(person, &[]) {
            if let Ok(st) = &m.store {
                let mut t = st
                    .pin_begin()
                    .map_err(|_| MailError::new(500, "mail.store_unavailable"))?;
                t.apply(address, category)
                    .map_err(|_| MailError::new(500, "mail.store_unavailable"))?;
                txs.push(t);
            }
        }
        let n = txs.len();
        for t in txs {
            t.commit()
                .map_err(|_| MailError::new(500, "mail.store_unavailable"))?;
        }
        Ok(n)
    }
}

#[cfg(test)]
mod tests {
    use super::highlight;

    #[test]
    fn highlights_are_word_prefixes_in_characters() {
        let t = ["dinner".to_string(), "friday".to_string()];
        assert_eq!(highlight("Dinner on Friday", &t), [[0, 6], [10, 16]]);
        assert_eq!(
            highlight("Caf\u{e9} au lait", &["cafe".to_string()]),
            [[0, 4]]
        );
        assert!(highlight("xinvoice", &["invoice".to_string()]).is_empty());
        assert_eq!(
            highlight("Invoice invoices", &["invoice".to_string()]),
            [[0, 7], [8, 15]]
        );
    }
}
