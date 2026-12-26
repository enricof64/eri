// SPDX-License-Identifier: MPL-2.0
//! Everything a pack must satisfy beyond its shape. Every refusal names the JSON path of the field.

use std::collections::{BTreeMap, BTreeSet};

use super::pack::*;
use crate::date;
use crate::error::{EngineError, Result};

const MAX_RULES: usize = 5_000;
const MAX_BRACKETS: usize = 64;
const MAX_TABLE_ENTRIES: usize = 20_000;
const MAX_BP: u32 = 10_000;
/// a sane ceiling for one amount: a trillion in cents leaves room and keeps sums inside i64
const MAX_CENTS: i64 = 100_000_000_000_000;
const MAX_YEARS: u8 = 30;

fn bad<T>(path: impl Into<String>, msg: impl Into<String>) -> Result<T> {
    Err(EngineError::invalid(&path.into(), msg))
}

fn ident_ok(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty()
        && b.len() <= 64
        && b[0].is_ascii_lowercase()
        && b.iter()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'_')
}

fn ident(path: &str, s: &str) -> Result<()> {
    if ident_ok(s) {
        Ok(())
    } else {
        bad(
            path,
            "must be 1-64 characters of a-z, 0-9 and _, starting with a letter",
        )
    }
}

fn bp(path: &str, v: u32) -> Result<()> {
    if v > MAX_BP {
        return bad(path, "a rate is at most 10000 basis points (100%)");
    }
    Ok(())
}

fn cents(path: &str, v: i64) -> Result<()> {
    if !(0..=MAX_CENTS).contains(&v) {
        return bad(path, "an amount is between 0 and 10^14 cents");
    }
    Ok(())
}

/// `MM-DD`; 29 February is accepted (the window is read in whichever year it falls).
fn month_day(path: &str, s: &str) -> Result<u32> {
    let b = s.as_bytes();
    if b.len() == 5 && b[2] == b'-' && b[..2].iter().chain(&b[3..]).all(u8::is_ascii_digit) {
        // 2000 is a leap year: it accepts 02-29 and nothing else that does not exist
        if let Ok(d) = date::parse(path, &format!("2000-{s}")) {
            return Ok(d as u32);
        }
    }
    bad(path, "must be MM-DD")
}

/// A `Dated` value: periods in order, none overlapping, each closed after it opens; `check` is run on every value.
fn dated<T>(path: &str, d: &Dated<T>, check: impl Fn(&str, &T) -> Result<()>) -> Result<()> {
    match d {
        Dated::Fixed(v) => check(path, v),
        Dated::ByDate(list) => {
            if list.is_empty() {
                return bad(path, "a dated value needs at least one period");
            }
            let mut prev_end: Option<i32> = None;
            for (i, p) in list.iter().enumerate() {
                let at = format!("{path}[{i}]");
                let from = date::parse(&format!("{at}.from"), &p.from)?;
                let to = match &p.to {
                    Some(t) => {
                        let t = date::parse(&format!("{at}.to"), t)?;
                        if t < from {
                            return bad(format!("{at}.to"), "a period cannot end before it starts");
                        }
                        Some(t)
                    }
                    None => {
                        if i + 1 != list.len() {
                            return bad(format!("{at}.to"), "only the last period may be open");
                        }
                        None
                    }
                };
                if let Some(e) = prev_end
                    && from <= e
                {
                    return bad(
                        format!("{at}.from"),
                        "periods must follow each other without overlap",
                    );
                }
                prev_end = to;
                check(&format!("{at}.value"), &p.value)?;
            }
            Ok(())
        }
    }
}

fn date_text(path: &str, s: &str) -> Result<i32> {
    date::parse(path, s)
}

pub(super) fn check(p: &Pack) -> Result<()> {
    // identity
    let b = p.country.as_bytes();
    if b.len() != 2 || !b.iter().all(u8::is_ascii_uppercase) {
        return bad("country", "must be two upper-case letters");
    }
    if !(2000..=2100).contains(&p.tax_year) {
        return bad("tax_year", "must be between 2000 and 2100");
    }
    if p.version == 0 {
        return bad("version", "versions start at 1");
    }
    date_text("as_of", &p.as_of)?;
    let cur = p.currency.as_bytes();
    if cur.len() != 3 || !cur.iter().all(u8::is_ascii_uppercase) {
        return bad("currency", "must be three upper-case letters");
    }

    // origin
    match (p.origin, &p.owner) {
        (Origin::Pack, Some(_)) => return bad("owner", "a shipped pack has no owner"),
        (Origin::Custom, None) => return bad("owner", "a custom set belongs to a person"),
        (Origin::Custom, Some(o)) if o.trim().is_empty() || o.len() > 128 => {
            return bad("owner", "must be 1-128 characters");
        }
        _ => {}
    }

    // sources
    let mut source_ids = BTreeSet::new();
    for (i, s) in p.sources.iter().enumerate() {
        ident(&format!("sources[{i}].id"), &s.id)?;
        if !source_ids.insert(s.id.as_str()) {
            return bad(format!("sources[{i}].id"), "duplicate source id");
        }
        if !s.url.starts_with("https://")
            || s.url.len() > 2048
            || s.url.chars().any(char::is_whitespace)
        {
            return bad(format!("sources[{i}].url"), "must be an https URL");
        }
    }
    if p.origin == Origin::Pack && p.sources.is_empty() {
        return bad("sources", "a shipped pack names its sources");
    }

    // mode
    match (p.mode, &p.flat_tax) {
        (Mode::FlatTax, None) => return bad("flat_tax", "the flat-tax mode needs `flat_tax`"),
        (Mode::Rules, Some(_)) => return bad("flat_tax", "only the flat-tax mode has `flat_tax`"),
        (Mode::FlatTax, Some(f)) => {
            bp("flat_tax.rate_bp", f.rate_bp)?;
            cents("flat_tax.allowance_cents", f.allowance_cents)?;
            if !p.rules.is_empty() {
                return bad(
                    "rules",
                    "the flat-tax mode has no rules: use the rules mode for anything more",
                );
            }
        }
        (Mode::Rules, None) => {
            if p.rules.is_empty() {
                return bad("rules", "a set in the rules mode needs at least one rule");
            }
        }
    }

    // rules
    if p.rules.len() > MAX_RULES {
        return Err(EngineError::too_large("rules", "too many rules"));
    }
    let mut ids = BTreeMap::new();
    for (i, r) in p.rules.iter().enumerate() {
        let at = format!("rules[{i}]");
        ident(&format!("{at}.id"), &r.id)?;
        if ids.insert(r.id.as_str(), i).is_some() {
            return bad(format!("{at}.id"), "duplicate rule id");
        }
        match (p.origin, r.confidence) {
            (Origin::Pack, None) => {
                return bad(
                    format!("{at}.confidence"),
                    "every value of a shipped pack says how sure it is",
                );
            }
            (Origin::Custom, Some(Confidence::Verified | Confidence::Secondary)) => {
                return bad(
                    format!("{at}.confidence"),
                    "a custom set is unverified by definition",
                );
            }
            _ => {}
        }
        if let Some(s) = &r.source
            && !source_ids.contains(s.as_str())
        {
            return bad(
                format!("{at}.source"),
                "names a source the pack does not list",
            );
        }
        if let Some(pl) = &r.pending_law
            && let Some(e) = &pl.expected
        {
            date_text(&format!("{at}.pending_law.expected"), e)?;
        }
    }

    // gaps: named, explained, and pointing at a source the pack lists
    let mut gap_ids = BTreeSet::new();
    for (i, g) in p.gaps.iter().enumerate() {
        let at = format!("gaps[{i}]");
        ident(&format!("{at}.id"), &g.id)?;
        if !gap_ids.insert(g.id.as_str()) {
            return bad(format!("{at}.id"), "duplicate gap id");
        }
        if g.note.trim().is_empty() || g.note.len() > 2000 {
            return bad(format!("{at}.note"), "1-2000 characters");
        }
        if let Some(s) = &g.source
            && !source_ids.contains(s.as_str())
        {
            return bad(
                format!("{at}.source"),
                "names a source the pack does not list",
            );
        }
    }

    // per-primitive checks, then cross references
    let mut groups_declared = BTreeSet::new();
    let mut groups_used = BTreeSet::new();
    let mut regimes = BTreeSet::new();
    let mut divisor_situations: BTreeSet<Option<&str>> = BTreeSet::new();
    let mut reliefs: BTreeMap<&str, Option<&str>> = BTreeMap::new();
    for (i, r) in p.rules.iter().enumerate() {
        let at = format!("rules[{i}].rule");
        match &r.rule {
            Primitive::BracketSchedule { base, brackets } => {
                ident(&format!("{at}.base"), base)?;
                bracket_schedule(&at, brackets)?;
            }
            Primitive::FlatRate { base, rate_bp } => {
                ident(&format!("{at}.base"), base)?;
                dated(&format!("{at}.rate_bp"), rate_bp, |p, v| bp(p, *v))?;
            }
            Primitive::Relief {
                base,
                rate_bp,
                ceiling_cents,
                floor_cents,
                group,
                overflow_to,
                carry_forward_years,
                ..
            } => {
                ident(&format!("{at}.base"), base)?;
                dated(&format!("{at}.rate_bp"), rate_bp, |p, v| bp(p, *v))?;
                if let Some(c) = ceiling_cents {
                    dated(&format!("{at}.ceiling_cents"), c, |p, v| cents(p, *v))?;
                }
                if let Some(f) = floor_cents {
                    cents(&format!("{at}.floor_cents"), *f)?;
                }
                if let (Some(f), Some(Dated::Fixed(c))) = (floor_cents, ceiling_cents)
                    && f > c
                {
                    return bad(
                        format!("{at}.floor_cents"),
                        "the floor is above the ceiling",
                    );
                }
                if let Some(g) = group {
                    ident(&format!("{at}.group"), g)?;
                    groups_used.insert((g.as_str(), i));
                }
                if let Some(y) = carry_forward_years
                    && (*y == 0 || *y > MAX_YEARS)
                {
                    return bad(format!("{at}.carry_forward_years"), "1 to 30 years");
                }
                reliefs.insert(r.id.as_str(), overflow_to.as_deref());
            }
            Primitive::GroupCeiling {
                group,
                ceiling_cents,
            } => {
                ident(&format!("{at}.group"), group)?;
                if !groups_declared.insert(group.as_str()) {
                    return bad(format!("{at}.group"), "the group already has a ceiling");
                }
                dated(&format!("{at}.ceiling_cents"), ceiling_cents, |p, v| {
                    cents(p, *v)
                })?;
            }
            Primitive::HouseholdDivisor {
                base,
                situation,
                parts,
                benefit_cap_per_part_cents,
            } => {
                ident(&format!("{at}.base"), base)?;
                if let Some(s) = situation {
                    ident(&format!("{at}.situation"), s)?;
                }
                if !divisor_situations.insert(situation.as_deref()) {
                    return bad(
                        format!("{at}.situation"),
                        "a second household table for the same situation",
                    );
                }
                if parts.is_empty() || parts.len() > 32 {
                    return bad(format!("{at}.parts"), "1 to 32 household sizes");
                }
                let mut last: Option<(u8, u32)> = None;
                for (j, h) in parts.iter().enumerate() {
                    let pj = format!("{at}.parts[{j}]");
                    if h.members == 0 {
                        return bad(
                            format!("{pj}.members"),
                            "a household has at least one member",
                        );
                    }
                    if h.parts_x100 < 100 || h.parts_x100 > 10_000 {
                        return bad(format!("{pj}.parts_x100"), "between 100 (1 part) and 10000");
                    }
                    if let Some((m, x)) = last
                        && (h.members <= m || h.parts_x100 < x)
                    {
                        return bad(pj, "household sizes ascend and parts never shrink");
                    }
                    last = Some((h.members, h.parts_x100));
                }
                if let Some(c) = benefit_cap_per_part_cents {
                    cents(&format!("{at}.benefit_cap_per_part_cents"), *c)?;
                }
            }
            Primitive::Taper {
                income_base,
                full_until_cents,
                zero_from_cents,
                max_cents,
                floor_cents,
                applies_to,
                situation,
            } => {
                ident(&format!("{at}.income_base"), income_base)?;
                if let Some(s) = situation {
                    ident(&format!("{at}.situation"), s)?;
                }
                cents(&format!("{at}.full_until_cents"), *full_until_cents)?;
                cents(&format!("{at}.zero_from_cents"), *zero_from_cents)?;
                cents(&format!("{at}.max_cents"), *max_cents)?;
                cents(&format!("{at}.floor_cents"), *floor_cents)?;
                if full_until_cents >= zero_from_cents {
                    return bad(
                        format!("{at}.zero_from_cents"),
                        "the taper must end after it starts",
                    );
                }
                if floor_cents > max_cents {
                    return bad(
                        format!("{at}.floor_cents"),
                        "the floor is above the maximum",
                    );
                }
                if let Some(a) = applies_to {
                    ident(&format!("{at}.applies_to"), a)?;
                }
            }
            Primitive::SurchargeTable {
                base,
                entries,
                default_rate_bp,
                ..
            } => {
                ident(&format!("{at}.base"), base)?;
                if entries.is_empty() {
                    return bad(format!("{at}.entries"), "a table needs entries");
                }
                if entries.len() > MAX_TABLE_ENTRIES {
                    return Err(EngineError::too_large(
                        &format!("{at}.entries"),
                        "too many entries",
                    ));
                }
                let mut codes = BTreeSet::new();
                for (j, e) in entries.iter().enumerate() {
                    let ej = format!("{at}.entries[{j}]");
                    if e.code.is_empty()
                        || e.code.len() > 32
                        || e.code.chars().any(char::is_whitespace)
                    {
                        return bad(format!("{ej}.code"), "1-32 characters, no spaces");
                    }
                    if !codes.insert(e.code.as_str()) {
                        return bad(format!("{ej}.code"), "duplicate code");
                    }
                    bp(&format!("{ej}.rate_bp"), e.rate_bp)?;
                    if let Some(x) = e.exemption_cents {
                        cents(&format!("{ej}.exemption_cents"), x)?;
                    }
                }
                if let Some(d) = default_rate_bp {
                    bp(&format!("{at}.default_rate_bp"), *d)?;
                }
            }
            Primitive::Clamp {
                base,
                floor_cents,
                cap_cents,
            } => {
                ident(&format!("{at}.base"), base)?;
                if floor_cents.is_none() && cap_cents.is_none() {
                    return bad(at, "a clamp needs a floor, a cap or both");
                }
                if let Some(f) = floor_cents {
                    cents(&format!("{at}.floor_cents"), *f)?;
                }
                if let Some(c) = cap_cents {
                    cents(&format!("{at}.cap_cents"), *c)?;
                }
                if let (Some(f), Some(c)) = (floor_cents, cap_cents)
                    && f > c
                {
                    return bad(format!("{at}.floor_cents"), "the floor is above the cap");
                }
            }
            Primitive::LossCarryForward { base, years } => {
                ident(&format!("{at}.base"), base)?;
                if *years == 0 || *years > MAX_YEARS {
                    return bad(format!("{at}.years"), "1 to 30 years");
                }
            }
            Primitive::RegimeFlatAbatement {
                regime,
                abatement_bp,
            } => {
                ident(&format!("{at}.regime"), regime)?;
                bp(&format!("{at}.abatement_bp"), *abatement_bp)?;
                if !regimes.insert(regime.as_str()) {
                    return bad(format!("{at}.regime"), "the regime is defined twice");
                }
            }
            Primitive::RegimeActualCosts { regime } => {
                ident(&format!("{at}.regime"), regime)?;
                if !regimes.insert(regime.as_str()) {
                    return bad(format!("{at}.regime"), "the regime is defined twice");
                }
            }
            Primitive::RegimeFlatTax { regime, rate_bp } => {
                ident(&format!("{at}.regime"), regime)?;
                bp(&format!("{at}.rate_bp"), *rate_bp)?;
                if !regimes.insert(regime.as_str()) {
                    return bad(format!("{at}.regime"), "the regime is defined twice");
                }
            }
            Primitive::RegimeSelection {
                income_base,
                threshold_cents,
                below,
                above,
                option_deadline,
            } => {
                ident(&format!("{at}.income_base"), income_base)?;
                cents(&format!("{at}.threshold_cents"), *threshold_cents)?;
                ident(&format!("{at}.below"), below)?;
                ident(&format!("{at}.above"), above)?;
                if below == above {
                    return bad(
                        format!("{at}.above"),
                        "the two sides of a threshold are two regimes",
                    );
                }
                if let Some(d) = option_deadline {
                    month_day(&format!("{at}.option_deadline"), d)?;
                }
            }
            Primitive::Calendar { events } => {
                if events.is_empty() {
                    return bad(format!("{at}.events"), "a calendar needs events");
                }
                let mut seen = BTreeSet::new();
                for (j, e) in events.iter().enumerate() {
                    let ej = format!("{at}.events[{j}]");
                    let f = month_day(&format!("{ej}.from"), &e.from)?;
                    let t = month_day(&format!("{ej}.to"), &e.to)?;
                    if e.year_offset > 2 {
                        return bad(
                            format!("{ej}.year_offset"),
                            "0 to 2 years after the tax year",
                        );
                    }
                    // a window inside one year may not run backwards; a window that wraps a year end is written as two events
                    if t < f {
                        return bad(
                            format!("{ej}.to"),
                            "the window ends before it starts: write two events across a year end",
                        );
                    }
                    if let Some(z) = &e.zone
                        && (z.is_empty() || z.len() > 32 || z.chars().any(char::is_whitespace))
                    {
                        return bad(format!("{ej}.zone"), "1-32 characters, no spaces");
                    }
                    if !seen.insert((e.kind as u8, e.zone.as_deref(), e.year_offset, f)) {
                        return bad(ej, "the same event is listed twice");
                    }
                }
            }
        }
    }

    // groups: a relief names a group that has a ceiling, and a ceiling with no member is a typo
    for (g, i) in &groups_used {
        if !groups_declared.contains(g) {
            return bad(
                format!("rules[{i}].rule.group"),
                "the group has no `group_ceiling` rule",
            );
        }
    }
    let used: BTreeSet<&str> = groups_used.iter().map(|(g, _)| *g).collect();
    for (i, r) in p.rules.iter().enumerate() {
        if let Primitive::GroupCeiling { group, .. } = &r.rule
            && !used.contains(group.as_str())
        {
            return bad(
                format!("rules[{i}].rule.group"),
                "no relief belongs to this group",
            );
        }
    }
    // overflow: to another relief, and never in a circle
    for (id, target) in &reliefs {
        if let Some(t) = target {
            if t == id {
                return bad(
                    format!("rules[{}].rule.overflow_to", ids[id]),
                    "a relief cannot overflow into itself",
                );
            }
            if !reliefs.contains_key(t) {
                return bad(
                    format!("rules[{}].rule.overflow_to", ids[id]),
                    "overflows into something that is not a relief",
                );
            }
            let mut cur = *t;
            let mut steps = 0;
            while let Some(Some(next)) = reliefs.get(cur) {
                steps += 1;
                if *next == *id || steps > reliefs.len() {
                    return bad(
                        format!("rules[{}].rule.overflow_to", ids[id]),
                        "overflow goes round in a circle",
                    );
                }
                cur = *next;
            }
        }
    }
    // regime selection names regimes the pack defines; a taper names a rule that exists
    for (i, r) in p.rules.iter().enumerate() {
        match &r.rule {
            Primitive::RegimeSelection { below, above, .. } => {
                for (k, v) in [("below", below), ("above", above)] {
                    if !regimes.contains(v.as_str()) {
                        return bad(
                            format!("rules[{i}].rule.{k}"),
                            "names a regime the pack does not define",
                        );
                    }
                }
            }
            Primitive::Taper {
                applies_to: Some(a),
                ..
            } if !ids.contains_key(a.as_str()) => {
                return bad(
                    format!("rules[{i}].rule.applies_to"),
                    "names a rule the pack does not have",
                );
            }
            _ => {}
        }
    }
    Ok(())
}

fn bracket_schedule(at: &str, brackets: &[Bracket]) -> Result<()> {
    if brackets.is_empty() || brackets.len() > MAX_BRACKETS {
        return bad(format!("{at}.brackets"), "1 to 64 brackets");
    }
    let mut last: i64 = -1;
    for (j, b) in brackets.iter().enumerate() {
        let bj = format!("{at}.brackets[{j}]");
        bp(&format!("{bj}.rate_bp"), b.rate_bp)?;
        let is_last = j + 1 == brackets.len();
        match b.up_to_cents {
            Some(u) => {
                cents(&format!("{bj}.up_to_cents"), u)?;
                if u <= last {
                    return bad(
                        format!("{bj}.up_to_cents"),
                        "brackets ascend: each edge is above the one before",
                    );
                }
                if is_last {
                    return bad(
                        format!("{bj}.up_to_cents"),
                        "the last bracket has no upper edge",
                    );
                }
                last = u;
            }
            None if !is_last => {
                return bad(
                    format!("{bj}.up_to_cents"),
                    "only the last bracket may be open",
                );
            }
            None => {}
        }
    }
    Ok(())
}
