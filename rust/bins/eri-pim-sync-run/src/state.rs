// SPDX-License-Identifier: MPL-2.0
//! `LinkState` as JSON: what the runner keeps between runs. Identifiers, versions and hashes; never an event's text.

use chrono::{DateTime, Utc};
use eri_pim_sync::types::{LinkState, ObjectLink, RemoteCursor, RemoteId, RemoteVersion};
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

pub fn to_json(st: &LinkState, last_run: Option<DateTime<Utc>>) -> Value {
    let objects: Map<String, Value> = st
        .objects
        .iter()
        .map(|(uid, o)| {
            (
                uid.clone(),
                json!({
                    "remote_id": o.remote_id.0,
                    "base_version": o.base_version.0,
                    "base_hash": o.base_hash,
                    "base_components": o.base_components,
                    "echo": o.echo.as_ref().map(|(v, h)| json!([v.0, h])),
                    "has_attendees": o.has_attendees,
                    "outside_window": o.outside_window,
                }),
            )
        })
        .collect();
    json!({
        "cursor": st.cursor.as_ref().map(|c| c.0.clone()),
        "first_sync_done": st.first_sync_done,
        "local_seq": st.local_seq,
        "objects": objects,
        "not_before": st.not_before.map(|t| t.to_rfc3339()),
        "failures": st.failures,
        "gone_since": st.gone_since.iter().map(|(u, t)| (u.clone(), Value::String(t.to_rfc3339()))).collect::<Map<String, Value>>(),
        "last_run_at": last_run.map(|t| t.to_rfc3339()),
    })
}

fn time(v: &Value) -> Option<DateTime<Utc>> {
    v.as_str()
        .and_then(|s| DateTime::parse_from_rfc3339(s).ok())
        .map(|t| t.with_timezone(&Utc))
}

/// A state that does not parse is a fresh one (the engine reads the remote in full and never writes before its first sync again).
pub fn from_json(v: &Value) -> (LinkState, Option<DateTime<Utc>>) {
    let mut st = LinkState {
        cursor: v["cursor"].as_str().map(|s| RemoteCursor(s.to_string())),
        first_sync_done: v["first_sync_done"].as_bool().unwrap_or(false),
        local_seq: v["local_seq"].as_u64().unwrap_or(0),
        not_before: time(&v["not_before"]),
        failures: v["failures"]
            .as_u64()
            .and_then(|n| u32::try_from(n).ok())
            .unwrap_or(0),
        ..LinkState::default()
    };
    if let Some(g) = v["gone_since"].as_object() {
        st.gone_since = g
            .iter()
            .filter_map(|(u, t)| Some((u.clone(), time(t)?)))
            .collect();
    }
    if let Some(o) = v["objects"].as_object() {
        for (uid, x) in o {
            let comps: BTreeMap<String, String> = x["base_components"]
                .as_object()
                .map(|m| {
                    m.iter()
                        .filter_map(|(k, v)| Some((k.clone(), v.as_str()?.to_string())))
                        .collect()
                })
                .unwrap_or_default();
            let echo = x["echo"].as_array().and_then(|a| {
                Some((
                    RemoteVersion(a.first()?.as_str()?.to_string()),
                    a.get(1)?.as_str()?.to_string(),
                ))
            });
            st.objects.insert(
                uid.clone(),
                ObjectLink {
                    uid: uid.clone(),
                    remote_id: RemoteId(x["remote_id"].as_str().unwrap_or("").to_string()),
                    base_version: RemoteVersion(
                        x["base_version"].as_str().unwrap_or("").to_string(),
                    ),
                    base_hash: x["base_hash"].as_str().unwrap_or("").to_string(),
                    base_components: comps,
                    echo,
                    has_attendees: x["has_attendees"].as_bool().unwrap_or(false),
                    outside_window: x["outside_window"].as_bool().unwrap_or(false),
                },
            );
        }
    }
    (st, time(&v["last_run_at"]))
}
