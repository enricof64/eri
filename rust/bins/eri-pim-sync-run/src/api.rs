// SPDX-License-Identifier: MPL-2.0
//! The native side as the runner sees it: the `/v1/pim/sync/runner/*` routes of eri-pim, with the signed actor of `eri-actorsig`.

use eri_connect_http::HttpTransport;
use eri_pim_sync::local::{
    LocalCalendar, LocalChange, LocalChangeKind, LocalError, LocalSeq, Origin,
};
use serde_json::{Value, json};
use std::cell::Cell;
use std::collections::BTreeSet;

/// One link as the runner needs it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Link {
    pub id: String,
    pub kind: String,
    pub owner: String,
    pub remote_ref: String,
    pub account_ref: String,
    pub base_url: String,
    pub direction: String,
    pub notify: String,
    pub invited: String,
    pub window_back_days: u32,
    pub max_writes_per_run: u32,
    pub interval_secs: u32,
    pub dry_run: bool,
}

impl Link {
    pub fn from_json(v: &Value) -> Option<Link> {
        let s = |k: &str| v.get(k).and_then(Value::as_str).map(str::to_string);
        let n = |k: &str| {
            v.get(k)
                .and_then(Value::as_u64)
                .and_then(|x| u32::try_from(x).ok())
        };
        Some(Link {
            id: s("id")?,
            kind: s("kind")?,
            owner: s("owner")?,
            remote_ref: s("remote_ref")?,
            account_ref: s("account_ref").unwrap_or_default(),
            base_url: s("base_url").unwrap_or_default(),
            direction: s("direction")?,
            notify: s("notify")?,
            invited: s("invited")?,
            window_back_days: n("window_back_days")?,
            max_writes_per_run: n("max_writes_per_run")?,
            interval_secs: n("interval_secs")?,
            dry_run: v.get("dry_run").and_then(Value::as_bool)?,
        })
    }
}

/// The native calendar and the runner's records, as a port: the HTTP client below, or a fake in the tests. Errors are codes.
pub trait Pim {
    /// the links that are enabled
    fn links(&self) -> Result<Vec<Link>, String>;
    fn journal(&self, link: &str, after: LocalSeq) -> Result<Vec<LocalChange>, String>;
    fn get(&self, link: &str, uid: &str) -> Result<Option<Vec<u8>>, String>;
    fn put(&self, link: &str, uid: &str, ics: &[u8]) -> Result<LocalSeq, String>;
    fn delete(&self, link: &str, uid: &str) -> Result<LocalSeq, String>;
    fn conflict_copy(&self, link: &str, uid: &str, ics: &[u8]) -> Result<LocalSeq, String>;
    fn state(&self, link: &str) -> Result<Option<Value>, String>;
    fn save_state(&self, link: &str, state: &Value) -> Result<(), String>;
    fn add_run(
        &self,
        link: &str,
        mode: &str,
        report: &Value,
        error: Option<&str>,
    ) -> Result<(), String>;
    fn confirmed(&self, link: &str) -> Result<BTreeSet<(String, String)>, String>;
}

/// The engine's `LocalCalendar` for one link, over the port.
pub struct LinkLocal<'a> {
    pub pim: &'a dyn Pim,
    pub link: &'a str,
}

fn le(e: String) -> LocalError {
    LocalError(e)
}

impl LocalCalendar for LinkLocal<'_> {
    fn journal_since(&self, after: LocalSeq) -> Result<Vec<LocalChange>, LocalError> {
        self.pim.journal(self.link, after).map_err(le)
    }
    fn get(&self, uid: &str) -> Result<Option<Vec<u8>>, LocalError> {
        self.pim.get(self.link, uid).map_err(le)
    }
    fn apply_upsert(&self, uid: &str, ics: &[u8]) -> Result<LocalSeq, LocalError> {
        self.pim.put(self.link, uid, ics).map_err(le)
    }
    fn apply_delete(&self, uid: &str) -> Result<LocalSeq, LocalError> {
        self.pim.delete(self.link, uid).map_err(le)
    }
    fn put_conflict_copy(&self, new_uid: &str, ics: &[u8]) -> Result<LocalSeq, LocalError> {
        self.pim.conflict_copy(self.link, new_uid, ics).map_err(le)
    }
}

pub fn origin_from(s: &str) -> Origin {
    match s {
        "person" => Origin::Person,
        "agent" => Origin::Agent,
        "sync" => Origin::Sync,
        "conflict" => Origin::Conflict,
        "rebuild" => Origin::Rebuild,
        // anything not recognised is data movement: never pushed
        _ => Origin::Import,
    }
}

fn pct(s: &str) -> String {
    let mut o = String::with_capacity(s.len());
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~') {
            o.push(b as char);
        } else {
            o.push_str(&format!("%{b:02X}"));
        }
    }
    o
}

/// The HTTP client of the eri-pim sync routes. Every request is signed as a service actor (`ERI_PIM_ACTOR_SECRET`).
pub struct HttpPim {
    base: String,
    secret: String,
    http: HttpTransport,
    seq: Cell<u64>,
    now: fn() -> i64,
}

impl HttpPim {
    pub fn new(base: &str, secret: &str, http: HttpTransport) -> HttpPim {
        HttpPim {
            base: base.trim_end_matches('/').to_string(),
            secret: secret.to_string(),
            http,
            seq: Cell::new(0),
            now: || {
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_or(0, |d| d.as_secs() as i64)
            },
        }
    }

    fn headers(&self, method: &str, path: &str) -> Result<Vec<(String, String)>, String> {
        let actor = json!({
            "user_id": "eri-sync-runner", "is_admin": false, "via": "service-token", "email": "",
            "scopes": ["all"], "write_scopes": null, "space": null, "deny": [],
            "bound_space": null, "bound_project": null, "capabilities": null,
            "service": true, "read_only": false, "impersonator": "", "imp_session": null,
        });
        let bytes = eri_actorsig::canon::canonical_bytes(&actor).map_err(|_| "actor")?;
        let b = eri_actorsig::b64::encode(&bytes);
        let ts = (self.now)();
        self.seq.set(self.seq.get() + 1);
        let rid = format!("sync-{ts}-{}-{}", std::process::id(), self.seq.get());
        let sg = eri_actorsig::sig::sign(&self.secret, method, path, ts, &rid, &b)
            .map_err(|_| "sign".to_string())?;
        Ok(vec![
            (eri_actorsig::H_ACTOR.into(), b),
            (eri_actorsig::H_TS.into(), ts.to_string()),
            (eri_actorsig::H_SIG.into(), sg),
            (eri_actorsig::H_REQUEST_ID.into(), rid),
        ])
    }

    /// (status, parsed JSON body or Null)
    fn call(
        &self,
        method: &str,
        path: &str,
        query: &str,
        body: Option<Vec<u8>>,
        json_body: bool,
    ) -> Result<(u16, Value), String> {
        let mut h = self.headers(method, path)?;
        if json_body {
            h.push(("Content-Type".into(), "application/json".into()));
        } else if body.is_some() {
            h.push(("Content-Type".into(), "text/calendar; charset=utf-8".into()));
        }
        let url = format!("{}{path}{query}", self.base);
        let (st, _, b) = self
            .http
            .call_internal(method, &url, &h, body.as_deref().unwrap_or(&[]))
            .map_err(|e| e.0)?;
        Ok((st, serde_json::from_slice(&b).unwrap_or(Value::Null)))
    }

    fn ok(
        &self,
        method: &str,
        path: &str,
        query: &str,
        body: Option<Vec<u8>>,
        j: bool,
    ) -> Result<Value, String> {
        let (st, v) = self.call(method, path, query, body, j)?;
        match st {
            200 | 201 => Ok(v),
            401 | 403 => Err("pim_refused".into()),
            404 => Err("pim_not_found".into()),
            _ => Err(format!("pim_status_{st}")),
        }
    }

    fn runner(&self, link: &str, rest: &str) -> String {
        format!("/v1/pim/sync/runner/{}{rest}", pct(link))
    }
}

impl Pim for HttpPim {
    fn links(&self) -> Result<Vec<Link>, String> {
        let v = self.ok("GET", "/v1/pim/sync/runner/links", "", None, false)?;
        Ok(v["links"]
            .as_array()
            .map(|a| a.iter().filter_map(Link::from_json).collect())
            .unwrap_or_default())
    }

    fn journal(&self, link: &str, after: LocalSeq) -> Result<Vec<LocalChange>, String> {
        let v = self.ok(
            "GET",
            &self.runner(link, "/journal"),
            &format!("?after={after}"),
            None,
            false,
        )?;
        let mut out = vec![];
        for c in v["changes"].as_array().map_or(&[][..], Vec::as_slice) {
            let at = c["at"]
                .as_str()
                .and_then(|t| chrono::DateTime::parse_from_rfc3339(t).ok())
                .map(|t| t.with_timezone(&chrono::Utc))
                .ok_or("bad_journal")?;
            out.push(LocalChange {
                seq: c["seq"].as_u64().ok_or("bad_journal")?,
                uid: c["uid"].as_str().ok_or("bad_journal")?.to_string(),
                kind: if c["op"] == "delete" {
                    LocalChangeKind::Delete
                } else {
                    LocalChangeKind::Upsert
                },
                origin: origin_from(c["origin"].as_str().unwrap_or("")),
                at,
                ics: c["ics"].as_str().map(|s| s.as_bytes().to_vec()),
            });
        }
        Ok(out)
    }

    fn get(&self, link: &str, uid: &str) -> Result<Option<Vec<u8>>, String> {
        let (st, v) = self.call(
            "GET",
            &self.runner(link, &format!("/objects/{}", pct(uid))),
            "",
            None,
            false,
        )?;
        match st {
            200 => Ok(v["ics"].as_str().map(|s| s.as_bytes().to_vec())),
            404 => Ok(None),
            _ => Err(format!("pim_status_{st}")),
        }
    }

    fn put(&self, link: &str, uid: &str, ics: &[u8]) -> Result<LocalSeq, String> {
        let v = self.ok(
            "PUT",
            &self.runner(link, &format!("/objects/{}", pct(uid))),
            "",
            Some(ics.to_vec()),
            false,
        )?;
        v["seq"].as_u64().ok_or_else(|| "bad_answer".into())
    }

    fn delete(&self, link: &str, uid: &str) -> Result<LocalSeq, String> {
        let v = self.ok(
            "DELETE",
            &self.runner(link, &format!("/objects/{}", pct(uid))),
            "",
            None,
            false,
        )?;
        v["seq"].as_u64().ok_or_else(|| "bad_answer".into())
    }

    fn conflict_copy(&self, link: &str, uid: &str, ics: &[u8]) -> Result<LocalSeq, String> {
        let v = self.ok(
            "POST",
            &self.runner(link, &format!("/conflict-copies/{}", pct(uid))),
            "",
            Some(ics.to_vec()),
            false,
        )?;
        v["seq"].as_u64().ok_or_else(|| "bad_answer".into())
    }

    fn state(&self, link: &str) -> Result<Option<Value>, String> {
        let v = self.ok("GET", &self.runner(link, "/state"), "", None, false)?;
        Ok(v.get("state").filter(|s| !s.is_null()).cloned())
    }

    fn save_state(&self, link: &str, state: &Value) -> Result<(), String> {
        self.ok(
            "PUT",
            &self.runner(link, "/state"),
            "",
            Some(state.to_string().into_bytes()),
            true,
        )
        .map(|_| ())
    }

    fn add_run(
        &self,
        link: &str,
        mode: &str,
        report: &Value,
        error: Option<&str>,
    ) -> Result<(), String> {
        let body = json!({"mode": mode, "report": report, "error": error});
        self.ok(
            "POST",
            &self.runner(link, "/runs"),
            "",
            Some(body.to_string().into_bytes()),
            true,
        )
        .map(|_| ())
    }

    fn confirmed(&self, link: &str) -> Result<BTreeSet<(String, String)>, String> {
        let v = self.ok("GET", &self.runner(link, "/confirmed"), "", None, false)?;
        Ok(v["confirmed"]
            .as_array()
            .map_or(&[][..], Vec::as_slice)
            .iter()
            .filter_map(|p| Some((p[0].as_str()?.to_string(), p[1].as_str()?.to_string())))
            .collect())
    }
}
