// SPDX-License-Identifier: MPL-2.0
//! The heatmap of a person: a year of days, each with how many things happened with them, and the summary a card shows ("last
//! contact", streaks). Pure: the rows come from `pim.interaction_day`, which is derived from the interactions, the events linked to the
//! person and the photo links (docs/dev/eri-pim-roadmap.md, "Heatmap").

use chrono::{Datelike, Duration, NaiveDate};
use std::collections::BTreeMap;

/// One row of the aggregate.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DayRow {
    pub day: NaiveDate,
    /// `call`, `message`, `mail`, `meeting`, `event`, `note`, `photo`
    pub kind: String,
    pub n: u32,
}

impl DayRow {
    pub fn from_text(day: &str, kind: String, n: u32) -> Option<DayRow> {
        Some(DayRow {
            day: NaiveDate::parse_from_str(day, "%Y-%m-%d").ok()?,
            kind,
            n,
        })
    }
}

/// What a kind of contact weighs. A call or a meeting says more than a message, a message more than a photo that happens to have both of
/// you in it. Whole numbers, so a fixture can pin them.
pub fn weight_of(kind: &str) -> u32 {
    match kind {
        "meeting" | "event" => 4,
        "call" => 3,
        "message" | "mail" => 2,
        "note" => 1,
        "photo" => 1,
        _ => 1,
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Day {
    pub day: NaiveDate,
    pub counts: BTreeMap<String, u32>,
    /// the sum of `n * weight_of(kind)` over the kinds that passed the filter
    pub weight: u32,
    /// 0 (nothing) to 4 (the busiest quartile of the year shown): the colour a cell gets
    pub level: u8,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Summary {
    /// the latest day with anything, on or before `today` (a future event is not contact yet)
    pub last_contact: Option<NaiveDate>,
    pub days_since: Option<i64>,
    /// consecutive days with anything, ending today or yesterday (a day that is not over is not a broken streak)
    pub current_streak: u32,
    pub longest_streak: u32,
    pub days_with_contact: u32,
    pub total: u32,
}

/// The days of the year `year`, each with its counts, weight and level, for the kinds in `only` (all when empty).
pub fn year(rows: &[DayRow], year: i32, only: &[&str]) -> Vec<Day> {
    let mut by: BTreeMap<NaiveDate, BTreeMap<String, u32>> = BTreeMap::new();
    for r in rows
        .iter()
        .filter(|r| r.day.year() == year && (only.is_empty() || only.contains(&r.kind.as_str())))
    {
        *by.entry(r.day)
            .or_default()
            .entry(r.kind.clone())
            .or_insert(0) += r.n;
    }
    let weights: Vec<u32> = by
        .values()
        .map(|c| c.iter().map(|(k, n)| n * weight_of(k)).sum())
        .collect();
    let mut sorted = weights.clone();
    sorted.sort_unstable();
    let level_of = |w: u32| -> u8 {
        if w == 0 || sorted.is_empty() {
            return 0;
        }
        // quartiles of the days that have anything: 1..=4
        let below = sorted.iter().filter(|x| **x < w).count();
        (1 + (below * 4 / sorted.len()).min(3)) as u8
    };
    let mut out = Vec::new();
    let Some(mut d) = NaiveDate::from_ymd_opt(year, 1, 1) else {
        return out;
    };
    while d.year() == year {
        let counts = by.get(&d).cloned().unwrap_or_default();
        let weight: u32 = counts.iter().map(|(k, n)| n * weight_of(k)).sum();
        out.push(Day {
            day: d,
            level: level_of(weight),
            counts,
            weight,
        });
        d += Duration::days(1);
    }
    out
}

/// Last contact and streaks over every row (a kind filter applies the same way as for [`year`]).
pub fn summary(rows: &[DayRow], today: NaiveDate, only: &[&str]) -> Summary {
    let mut days: BTreeMap<NaiveDate, u32> = BTreeMap::new();
    for r in rows
        .iter()
        .filter(|r| only.is_empty() || only.contains(&r.kind.as_str()))
    {
        *days.entry(r.day).or_insert(0) += r.n;
    }
    let past: Vec<NaiveDate> = days.keys().copied().filter(|d| *d <= today).collect();
    let last = past.last().copied();
    let (mut longest, mut run, mut prev): (u32, u32, Option<NaiveDate>) = (0, 0, None);
    for d in &past {
        run = if prev.is_some_and(|p| *d - p == Duration::days(1)) {
            run + 1
        } else {
            1
        };
        longest = longest.max(run);
        prev = Some(*d);
    }
    let current = match last {
        Some(l) if today - l <= Duration::days(1) => run,
        _ => 0,
    };
    Summary {
        last_contact: last,
        days_since: last.map(|l| (today - l).num_days()),
        current_streak: current,
        longest_streak: longest,
        days_with_contact: past.len() as u32,
        total: past.iter().map(|d| days[d]).sum(),
    }
}

/// The `pim.interaction_day` kind of an interaction's `source` and `kind`.
pub fn kind_of_interaction(source: &str, kind: &str) -> &'static str {
    match source {
        "call_note" | "call_transcript" => "call",
        "messaging" => "message",
        "mail" => "mail",
        "photo" => "photo",
        _ => match kind {
            "phone" | "call" => "call",
            "meeting" | "lunch" | "visit" => "meeting",
            "message" | "sms" | "chat" => "message",
            "email" | "mail" => "mail",
            _ => "note",
        },
    }
}
