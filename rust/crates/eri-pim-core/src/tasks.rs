// SPDX-License-Identifier: MPL-2.0
//! Tasks (`VTODO`, RFC 5545 3.6.2) as a calendar server must understand them: what a task is (status, priority, dates, parent),
//! when it falls inside a time range (RFC 4791 9.9, which is NOT the rule for events), the sub-task tree (`RELATED-TO`), and
//! completing a task or one occurrence of a recurring one.
//!
//! Stored bytes stay exactly as a client wrote them; nothing here rewrites a stored object except [`complete`], which a caller
//! uses to build the object a person's "done" produces. Pure: no clock (the caller passes `now`), no I/O, nothing is sent.

use crate::Error;
use crate::content::{Line, unescape_text};
use crate::ical::{Calendar, Component};
use crate::recur::{self, When, Zone};
use crate::vtz::Zones;
use chrono::{DateTime, Duration, Utc};
use chrono_tz::Tz as Named;
use std::collections::{BTreeMap, BTreeSet};

/// A `VTODO` as the lists show it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Task {
    pub uid: String,
    pub summary: String,
    /// upper case; `NEEDS-ACTION` when the object says nothing
    pub status: String,
    pub percent: Option<u8>,
    /// 0 = undefined, 1 highest .. 9 lowest (RFC 5545 3.8.1.9)
    pub priority: u8,
    pub start: Option<DateTime<Utc>>,
    pub due: Option<DateTime<Utc>>,
    pub completed: Option<DateTime<Utc>>,
    pub created: Option<DateTime<Utc>>,
    /// the UIDs it names as its parent (`RELATED-TO`, `RELTYPE` absent or `PARENT`)
    pub parents: Vec<String>,
    /// the UIDs it names as its children (`RELTYPE=CHILD`)
    pub children: Vec<String>,
    pub recurring: bool,
}

impl Task {
    /// done, or no longer wanted
    pub fn is_closed(&self) -> bool {
        self.completed.is_some() || self.status == "COMPLETED" || self.status == "CANCELLED"
    }
}

fn master(cal: &Calendar) -> Option<&Component> {
    let items = cal.items();
    items
        .iter()
        .copied()
        .find(|c| c.prop("RECURRENCE-ID").is_none())
        .or_else(|| items.first().copied())
}

fn text(c: &Component, k: &str) -> String {
    c.prop(k)
        .map(|l| unescape_text(&l.value))
        .unwrap_or_default()
}

fn at(c: &Component, k: &str, zs: &Zones, local: Named) -> Option<DateTime<Utc>> {
    recur::when_of(c, k, zs).map(|w| w.instant(local))
}

/// `(parents, children)` named by the `RELATED-TO` lines of a component.
fn relations(c: &Component) -> (Vec<String>, Vec<String>) {
    let (mut p, mut ch) = (Vec::new(), Vec::new());
    for l in c.props.iter().filter(|l| l.name == "RELATED-TO") {
        let uid = unescape_text(l.value.trim());
        if uid.is_empty() {
            continue;
        }
        match l
            .param("RELTYPE")
            .unwrap_or_else(|| "PARENT".into())
            .to_ascii_uppercase()
            .as_str()
        {
            "PARENT" => p.push(uid),
            "CHILD" => ch.push(uid),
            _ => {} // SIBLING and extensions: kept in the bytes, not part of the tree
        }
    }
    (p, ch)
}

/// The task a calendar object is, or `None` when it is not a `VTODO`.
pub fn info(cal: &Calendar, local: Named) -> Option<Task> {
    let m = master(cal)?;
    if m.name != "VTODO" {
        return None;
    }
    let zs = Zones::of(cal);
    let (parents, children) = relations(m);
    Some(Task {
        uid: text(m, "UID"),
        summary: text(m, "SUMMARY"),
        status: {
            let s = text(m, "STATUS").to_ascii_uppercase();
            if s.is_empty() {
                "NEEDS-ACTION".into()
            } else {
                s
            }
        },
        percent: m
            .prop("PERCENT-COMPLETE")
            .and_then(|l| l.value.trim().parse::<u8>().ok())
            .filter(|p| *p <= 100),
        priority: m
            .prop("PRIORITY")
            .and_then(|l| l.value.trim().parse::<u8>().ok())
            .filter(|p| *p <= 9)
            .unwrap_or(0),
        start: at(m, "DTSTART", &zs, local),
        due: at(m, "DUE", &zs, local),
        completed: at(m, "COMPLETED", &zs, local),
        created: at(m, "CREATED", &zs, local),
        parents,
        children,
        recurring: m.prop("RRULE").is_some() || m.prop("RDATE").is_some(),
    })
}

/// Is a `VTODO` object inside `[from, to)`? RFC 4791 9.9: the answer depends on which of DTSTART, DUE (or DURATION), COMPLETED and
/// CREATED the task has. A task with none of them is always inside. A recurring task is inside when one of its occurrences is
/// (an occurrence is DTSTART to DUE, as for the series), or when an override is.
pub fn in_range(cal: &Calendar, from: DateTime<Utc>, to: DateTime<Utc>, local: Named) -> bool {
    let zs = Zones::of(cal);
    let items = cal.items();
    let Some(m) = master(cal) else { return false };
    let single = |c: &Component| -> bool {
        let start = at(c, "DTSTART", &zs, local);
        let mut due = at(c, "DUE", &zs, local);
        if due.is_none()
            && let (Some(s), Some(d)) = (
                start,
                c.prop("DURATION")
                    .and_then(|l| crate::ical::parse_duration(&l.value)),
            )
        {
            due = Some(s + d);
        }
        let completed = at(c, "COMPLETED", &zs, local);
        let created = at(c, "CREATED", &zs, local);
        match (start, due, completed, created) {
            // DTSTART and DUE (or DURATION)
            (Some(s), Some(d), _, _) => (from < d || from <= s) && (to > s || to >= d),
            (Some(s), None, _, _) => from <= s && to > s,
            (None, Some(d), _, _) => from < d && to >= d,
            (None, None, Some(c), Some(k)) => (from <= k || from <= c) && (to >= k || to >= c),
            (None, None, Some(c), None) => from <= c && to >= c,
            (None, None, None, Some(k)) => to > k,
            (None, None, None, None) => true,
        }
    };
    let series = m.prop("RRULE").is_some() || m.prop("RDATE").is_some();
    if series && recur::when_of(m, "DTSTART", &zs).is_some() {
        // occurrences from the rule, with the task's own DUE as the end of each
        if recur::instances(cal, from, to, local, 1).is_ok_and(|v| !v.is_empty()) {
            return true;
        }
        return items
            .iter()
            .filter(|c| c.prop("RECURRENCE-ID").is_some())
            .any(|c| single(c));
    }
    items.iter().any(|c| single(c))
}

/// Is every property of a task one a client may have written? Returns the first reason it is not. Used to refuse a `PUT` that no
/// task client would send on purpose; the stored bytes are still the client's own.
pub fn check(cal: &Calendar) -> Result<(), &'static str> {
    for c in cal.items().into_iter().filter(|c| c.name == "VTODO") {
        // RFC 5545 3.6.2: DUE and DURATION do not appear together
        if c.prop("DUE").is_some() && c.prop("DURATION").is_some() {
            return Err("DUE and DURATION together");
        }
        let uid = text(c, "UID");
        let (p, ch) = relations(c);
        if p.iter().chain(&ch).any(|u| *u == uid) {
            return Err("a task cannot be its own parent or child");
        }
    }
    Ok(())
}

/// One node of the sub-task tree.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Node {
    pub uid: String,
    pub children: Vec<Node>,
}

/// The tree of a list. A task is a child of the parent it names (`RELATED-TO` / `RELTYPE=PARENT`), or of the task that names it as
/// `CHILD`; a parent that is not in the list makes the task a root (a dangling link never hides a task). A cycle (two tasks naming
/// each other) is cut: the task that closes it becomes a root. Order: as given.
pub fn tree(tasks: &[Task]) -> Vec<Node> {
    let known: BTreeSet<&str> = tasks.iter().map(|t| t.uid.as_str()).collect();
    let mut parent_of: BTreeMap<&str, &str> = BTreeMap::new();
    for t in tasks {
        for p in &t.parents {
            if known.contains(p.as_str()) && *p != t.uid {
                parent_of.entry(t.uid.as_str()).or_insert(p.as_str());
            }
        }
        for ch in &t.children {
            if known.contains(ch.as_str()) && *ch != t.uid {
                parent_of.entry(ch.as_str()).or_insert(t.uid.as_str());
            }
        }
    }
    // cut cycles: walk up from each task, in order; when the walk comes back to it, the task is a root (one cut per cycle)
    for t in tasks {
        let mut seen = BTreeSet::new();
        let mut cur = t.uid.as_str();
        seen.insert(cur);
        while let Some(p) = parent_of.get(cur).copied() {
            if p == t.uid {
                parent_of.remove(t.uid.as_str());
                break;
            }
            if !seen.insert(p) {
                break; // a cycle that does not contain this task: its own members cut it
            }
            cur = p;
        }
    }
    fn build<'a>(uid: &'a str, order: &[&'a str], parent_of: &BTreeMap<&'a str, &'a str>) -> Node {
        Node {
            uid: uid.to_string(),
            children: order
                .iter()
                .filter(|c| parent_of.get(**c) == Some(&uid))
                .map(|c| build(c, order, parent_of))
                .collect(),
        }
    }
    let order: Vec<&str> = tasks.iter().map(|t| t.uid.as_str()).collect();
    order
        .iter()
        .filter(|u| !parent_of.contains_key(**u))
        .map(|u| build(u, &order, &parent_of))
        .collect()
}

fn set(c: &mut Component, name: &str, value: &str) {
    c.props.retain(|l| l.name != name);
    c.props.push(Line::new(name, value));
}

fn stamp(now: DateTime<Utc>) -> String {
    now.format("%Y%m%dT%H%M%SZ").to_string()
}

fn bump_sequence(c: &mut Component) {
    let n = c
        .prop("SEQUENCE")
        .and_then(|l| l.value.trim().parse::<i64>().ok())
        .unwrap_or(0);
    set(c, "SEQUENCE", &(n + 1).to_string());
}

fn mark_done(c: &mut Component, now: DateTime<Utc>) {
    set(c, "STATUS", "COMPLETED");
    set(c, "PERCENT-COMPLETE", "100");
    set(c, "COMPLETED", &stamp(now));
    set(c, "LAST-MODIFIED", &stamp(now));
    set(c, "DTSTAMP", &stamp(now));
    bump_sequence(c);
}

/// A wall time written back in the form `like` (its `TZID` / `VALUE` parameters) used.
fn line_like(name: &str, like: &Line, w: &When) -> Line {
    let mut l = Line::new(name, "");
    l.params = like
        .params
        .iter()
        .filter(|(n, _)| n == "TZID" || n == "VALUE")
        .cloned()
        .collect();
    l.value = match w.zone {
        Zone::Date => w.naive.format("%Y%m%d").to_string(),
        Zone::Utc => format!("{}Z", w.naive.format("%Y%m%dT%H%M%S")),
        _ => w.naive.format("%Y%m%dT%H%M%S").to_string(),
    };
    l
}

/// What a person's "done" makes of a task, as a new object.
///
/// - a plain task: `STATUS:COMPLETED`, `PERCENT-COMPLETE:100`, `COMPLETED:<now>`;
/// - a recurring task and `occurrence = Some(instant)` (the start of the occurrence, UTC): that occurrence becomes an override
///   (`RECURRENCE-ID`) marked completed, the series and the other occurrences untouched (RFC 5545 3.8.4.4);
/// - a recurring task and no `occurrence`: refused, a series is not "done" as a whole.
pub fn complete(
    cal: &Calendar,
    occurrence: Option<DateTime<Utc>>,
    now: DateTime<Utc>,
    local: Named,
) -> Result<Calendar, Error> {
    let m = master(cal).ok_or(Error::UnsupportedComponent)?;
    if m.name != "VTODO" {
        return Err(Error::UnsupportedComponent);
    }
    let series = m.prop("RRULE").is_some() || m.prop("RDATE").is_some();
    let mut out = cal.clone();
    if !series {
        for c in out
            .root
            .children
            .iter_mut()
            .filter(|c| c.name == "VTODO" && c.prop("RECURRENCE-ID").is_none())
        {
            mark_done(c, now);
        }
        return Ok(out);
    }
    let Some(when) = occurrence else {
        return Err(Error::BadLine);
    };
    let zs = Zones::of(cal);
    let start_line = m.prop("DTSTART").ok_or(Error::BadLine)?.clone();
    // the occurrence must be one the series (with its overrides) really has
    let found = recur::instances(
        cal,
        when - Duration::seconds(1),
        when + Duration::seconds(1),
        local,
        50,
    )?
    .into_iter()
    .find(|i| i.start_utc == when)
    .ok_or(Error::BadLine)?;
    let _ = zs;
    // an override of that occurrence exists already: complete it in place
    for c in out
        .root
        .children
        .iter_mut()
        .filter(|c| c.name == "VTODO" && c.prop("RECURRENCE-ID").is_some())
    {
        let same = c
            .prop("RECURRENCE-ID")
            .and_then(|l| {
                When::parse(
                    &l.value,
                    l.param("TZID").as_deref(),
                    l.has_param_value("VALUE", "DATE"),
                )
            })
            .is_some_and(|w| w.instant(local) == when);
        if same {
            mark_done(c, now);
            return Ok(out);
        }
    }
    let mut o = m.clone();
    o.props
        .retain(|l| !matches!(l.name.as_str(), "RRULE" | "RDATE" | "EXDATE" | "EXRULE"));
    let rid = line_like("RECURRENCE-ID", &start_line, &found.start);
    o.props.push(rid);
    o.props.retain(|l| l.name != "DTSTART");
    o.props
        .push(line_like("DTSTART", &start_line, &found.start));
    if let Some(due) = m.prop("DUE") {
        o.props.retain(|l| l.name != "DUE");
        o.props.push(line_like("DUE", due, &found.end));
    }
    mark_done(&mut o, now);
    out.root.children.push(o);
    Ok(out)
}
