// SPDX-License-Identifier: MPL-2.0
//! The external personal-CRM REST connector: contacts, notes, activities (interactions) and reminders, read with `GET` only.
//!
//! The shape it expects is the one the Brain already reads from such a service (`brain_api/crm.py`) and that the golden fake of
//! `shared/pim-golden/gen.py` reproduces: paged JSON `{"data": [...], "meta": {"last_page": N}}`; a contact with
//! `information.{career,dates.birthdate}`, `contactFields[]`, `tags[]`; sub-resources under `/api/contacts/{id}/{notes,
//! activities,reminders}`. A different CRM needs a different connector; the neutral output ([`SrcPerson`]) is the same.

use crate::bundle::{Bundle, SourceKind, SrcActivity, SrcNote, SrcPerson, SrcReminder};
use crate::dav::FetchError;
use crate::transport::{Auth, Method, Request, Transport, join};
use serde_json::Value;

const PAGE: usize = 100;
const MAX_PAGES: usize = 5_000;

#[derive(Debug, Clone)]
pub struct CrmConnector {
    pub source_id: String,
    pub base: String,
    pub auth: Auth,
}

fn s(v: &Value, k: &str) -> String {
    v.get(k).and_then(Value::as_str).unwrap_or("").to_string()
}

fn date_part(v: &str) -> String {
    v.get(..10).unwrap_or(v).to_string()
}

impl CrmConnector {
    fn get(&self, t: &dyn Transport, path: &str) -> Result<Value, FetchError> {
        let url = join(&self.base, path).ok_or(FetchError::Protocol("off_origin"))?;
        let mut headers = vec![
            ("Accept".to_string(), "application/json".to_string()),
            ("User-Agent".to_string(), "eri-pim-import".to_string()),
        ];
        if let Some(a) = self.auth.header() {
            headers.push(("Authorization".into(), a));
        }
        let r = t.send(&Request {
            method: Method::Get,
            url,
            headers,
            body: vec![],
        })?;
        if !(200..300).contains(&r.status) {
            return Err(FetchError::Protocol("status"));
        }
        serde_json::from_slice(&r.body).map_err(|_| FetchError::Protocol("not_json"))
    }

    /// Every page of a list route.
    fn all(&self, t: &dyn Transport, path: &str) -> Result<Vec<Value>, FetchError> {
        let sep = if path.contains('?') { '&' } else { '?' };
        let mut out = vec![];
        for page in 1..=MAX_PAGES {
            let j = self.get(t, &format!("{path}{sep}limit={PAGE}&page={page}"))?;
            if let Some(d) = j.get("data").and_then(Value::as_array) {
                out.extend(d.iter().cloned());
            }
            let last = j
                .pointer("/meta/last_page")
                .and_then(Value::as_u64)
                .unwrap_or(1) as usize;
            if page >= last {
                break;
            }
        }
        Ok(out)
    }

    pub fn pull(&self, t: &dyn Transport, fetched_at: &str) -> Result<Bundle, FetchError> {
        let mut b = Bundle::new(&self.source_id, SourceKind::Crm, fetched_at);
        for c in self.all(t, "/api/contacts?with=contactfields")? {
            let Some(id) = c.get("id").and_then(Value::as_i64) else {
                continue;
            };
            let info = c.get("information").cloned().unwrap_or(Value::Null);
            let bd = info.pointer("/dates/birthdate");
            let birthdate = bd
                .and_then(|b| b.get("date"))
                .and_then(Value::as_str)
                .map(date_part)
                .map(|d| {
                    if bd
                        .and_then(|b| b.get("is_year_unknown"))
                        .and_then(Value::as_bool)
                        == Some(true)
                    {
                        format!("0000{}", &d[4.min(d.len())..])
                    } else {
                        d
                    }
                });
            let mut p = SrcPerson {
                id,
                uuid: c.get("uuid").and_then(Value::as_str).map(str::to_string),
                first_name: s(&c, "first_name"),
                last_name: s(&c, "last_name"),
                nickname: s(&c, "nickname"),
                description: s(&c, "description"),
                job: info
                    .pointer("/career/job")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                company: info
                    .pointer("/career/company")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                birthdate,
                has_avatar_url: info
                    .pointer("/avatar/url")
                    .and_then(Value::as_str)
                    .is_some_and(|u| !u.is_empty())
                    || c.pointer("/avatar/url")
                        .and_then(Value::as_str)
                        .is_some_and(|u| !u.is_empty()),
                ..Default::default()
            };
            for f in c
                .get("contactFields")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
            {
                let ty = f
                    .pointer("/contact_field_type/type")
                    .and_then(Value::as_str)
                    .unwrap_or("");
                let v = s(f, "content");
                if v.is_empty() {
                    continue;
                }
                match ty {
                    "phone" => p.phones.push(v),
                    "email" => p.emails.push(v),
                    _ => {}
                }
            }
            p.tags = c
                .get("tags")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(|t| t.get("name").and_then(Value::as_str).map(str::to_string))
                .collect();
            // sub-resources: a failed read is counted, never read as "none"
            match self.all(t, &format!("/api/contacts/{id}/notes")) {
                Ok(v) => {
                    for n in v {
                        if let Some(nid) = n.get("id").and_then(Value::as_i64) {
                            p.notes.push(SrcNote {
                                id: nid,
                                body: s(&n, "body"),
                                favorited: n
                                    .get("is_favorited")
                                    .and_then(Value::as_bool)
                                    .unwrap_or(false),
                                created_at: s(&n, "created_at"),
                                updated_at: s(&n, "updated_at"),
                            });
                        }
                    }
                }
                Err(_) => *b.skipped.entry("notes_failed".into()).or_default() += 1,
            }
            match self.all(t, &format!("/api/contacts/{id}/activities")) {
                Ok(v) => {
                    for a in v {
                        if let Some(aid) = a.get("id").and_then(Value::as_i64) {
                            p.activities.push(SrcActivity {
                                id: aid,
                                summary: s(&a, "summary"),
                                description: s(&a, "description"),
                                happened_at: date_part(&s(&a, "happened_at")),
                            });
                        }
                    }
                }
                Err(_) => *b.skipped.entry("activities_failed".into()).or_default() += 1,
            }
            match self.all(t, &format!("/api/contacts/{id}/reminders")) {
                Ok(v) => {
                    for r in v {
                        if let Some(rid) = r.get("id").and_then(Value::as_i64) {
                            p.reminders.push(SrcReminder {
                                id: rid,
                                title: s(&r, "title"),
                                initial_date: date_part(&s(&r, "initial_date")),
                                frequency_type: s(&r, "frequency_type"),
                                frequency_number: r
                                    .get("frequency_number")
                                    .and_then(Value::as_i64)
                                    .unwrap_or(1)
                                    .clamp(1, 1000)
                                    as i32,
                                next_expected_date: r
                                    .get("next_expected_date")
                                    .and_then(Value::as_str)
                                    .map(date_part),
                            });
                        }
                    }
                }
                Err(_) => *b.skipped.entry("reminders_failed".into()).or_default() += 1,
            }
            b.people.push(p);
        }
        b.people.sort_by_key(|p| p.id);
        Ok(b)
    }
}
