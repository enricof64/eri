// SPDX-License-Identifier: MPL-2.0
//! `tax_estimate`: the calculation behind `FINANCE_PLAN_CASHFLOW_TAX` (docs/dev/eri-finance-cashflow.md, 27.5 and 27.6).
//!
//! From ONE parameter pack (data, in the request) and the inputs of a person (incomes, confirmed declared items, payments, household)
//! it estimates the tax of the WHOLE personal income pool, the reserve to set aside, and a comparison of the tax already advanced
//! (withholdings, instalments) against the tax due.
//!
//! * **An estimate and nothing else.** Every result says `estimate: true` and carries the disclaimer. The engine never files, never
//!   contacts anyone and never writes: declared items that are not `confirmed` are LISTED as proposals and ignored by the sum.
//! * **No country in code.** Everything that depends on a country is a rule of the pack; the engine only knows the closed vocabulary.
//! * **Deterministic, integers.** Cents and basis points, half-up rounding, `BTreeMap` iteration, no clock (`today` is an input).
//! * **A missing pack is never guessed.** No shipped pack for the country and year: the person's custom set is used when one is on
//!   file (labelled «custom, unverified»), otherwise the error is `no_pack`.
//! * **Not hidden.** A rule of confidence `unknown` is NOT applied and is listed; a rule on a law not yet in force is applied and
//!   listed as at risk; what the pack says it does not model is printed back as «not modelled».
//!
//! The order of the calculation: incomes (regimes) -> personal pool -> deductions from the base -> brackets (with the household
//! divisor) -> tapers and reductions of the tax (never below zero) -> flat taxes of separate regimes -> local surcharges -> levies ->
//! refundable credits -> balance against what was advanced.

use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::pack::{
    Bracket, CalendarEvent, Confidence, Dated, EventKind, FlatTax, HouseholdPart, Level, Mode,
    Origin, Pack, Primitive, ReliefKind, Rule, load_value,
};
use super::registry::{PackSet, Selector};
use crate::date;
use crate::error::{EngineError, Result};

pub const DISCLAIMER: &str = "estimate, not tax advice";
const MAX_CENTS: i64 = 100_000_000_000_000;
const MAX_ITEMS: usize = 5_000;
const MAX_PACKS: usize = 64;

fn bad<T>(path: impl AsRef<str>, msg: impl Into<String>) -> Result<T> {
    Err(EngineError::invalid(path.as_ref(), msg))
}

fn ident_ok(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty()
        && b.len() <= 64
        && b[0].is_ascii_lowercase()
        && b.iter()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'_')
}

// ── request ──────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Household {
    /// `single`, `couple`...: picks the household table and the situation-tagged tapers of the pack
    #[serde(default)]
    pub situation: Option<String>,
    /// members of the household in the sense of the pack's table; default 1 (single) or 2 (couple)
    #[serde(default)]
    pub members: Option<u8>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Residence {
    #[serde(default)]
    pub region: Option<String>,
    #[serde(default)]
    pub municipality: Option<String>,
    /// the calendar zone (`zone1`...), when a pack has zoned windows
    #[serde(default)]
    pub zone: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Income {
    /// what the pack's rules call the base (`employment`, `rental_unfurnished`...)
    pub kind: String,
    pub gross_cents: i64,
    /// a variable income: the range the estimate draws its low and high from
    #[serde(default)]
    pub gross_low_cents: Option<i64>,
    #[serde(default)]
    pub gross_high_cents: Option<i64>,
    #[serde(default)]
    pub costs_cents: i64,
    /// income tax already withheld at source on this income (from the payslips)
    #[serde(default)]
    pub withheld_cents: i64,
    /// a regime of the pack the person chose; none = the pack's selection by threshold, else the ordinary pool
    #[serde(default)]
    pub regime: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Declared {
    pub kind: String,
    pub base_cents: i64,
    /// the date the expense was paid (`YYYY-MM-DD`); default the last day of the tax year
    #[serde(default)]
    pub date: Option<String>,
    /// only `confirmed` counts; anything else is a proposal (a tax agent only proposes)
    #[serde(default)]
    pub state: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Payment {
    pub date: String,
    /// `withholding`, `instalment`, `balance` (paid) or `refund` (received)
    pub kind: String,
    pub cents: i64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EstimateParams {
    /// the parameter sets available, shipped and custom, as documents (resolved and passed by the caller: no file, no network)
    pub packs: Vec<Value>,
    pub country: String,
    pub tax_year: u16,
    /// a version to use (a past estimate keeps its version); none = the latest
    #[serde(default)]
    pub pin: Option<u32>,
    /// whose custom set to use; with `use_custom` or when no shipped pack exists
    #[serde(default)]
    pub custom_owner: Option<String>,
    /// the person's own set replaces the shipped pack (the override layer)
    #[serde(default)]
    pub use_custom: bool,
    #[serde(default)]
    pub household: Household,
    #[serde(default)]
    pub residence: Residence,
    pub incomes: Vec<Income>,
    #[serde(default)]
    pub declared: Vec<Declared>,
    #[serde(default)]
    pub payments: Vec<Payment>,
    pub today: String,
}

// ── result ───────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq)]
pub struct Triple {
    pub low: i64,
    pub expected: i64,
    pub high: i64,
}

#[derive(Debug, Serialize)]
pub struct PackRef {
    pub country: String,
    pub tax_year: u16,
    pub version: u32,
    pub as_of: String,
    pub origin: Origin,
    /// «custom, unverified» for a person's own set
    #[serde(skip_serializing_if = "Option::is_none")]
    pub label: Option<&'static str>,
    /// `pack`, `custom` (asked for) or `custom_fallback` (no shipped pack for this country and year)
    pub used: &'static str,
}

#[derive(Debug, Serialize)]
pub struct Line {
    pub rule: String,
    pub primitive: &'static str,
    /// `tax`, `reduction`, `credit`, `flat_tax`, `surcharge`, `levy`, `deduction`
    pub effect: &'static str,
    pub cents: i64,
    pub confidence: Confidence,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
    pub at_risk: bool,
}

#[derive(Debug, Serialize)]
pub struct Applied {
    pub rule: String,
    pub kind: String,
    pub base_cents: i64,
    pub eligible_cents: i64,
    pub effect_cents: i64,
    pub relief: ReliefKind,
}

#[derive(Debug, Serialize)]
pub struct CreditLine {
    pub rule: String,
    pub kind: String,
    pub cents: i64,
    pub refundable: bool,
    /// the part of a non-refundable reduction lost because the tax ran out
    pub lost_cents: i64,
}

#[derive(Debug, Serialize)]
pub struct RegimeUse {
    pub kind: String,
    pub regime: String,
    /// `input`, `selection` or `default`
    pub reason: &'static str,
}

#[derive(Debug, Serialize)]
pub struct ScheduleItem {
    pub kind: EventKind,
    pub from: String,
    pub to: String,
    pub estimated: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub zone: Option<String>,
    /// the balance, signed: positive is owed, negative is a refund (only on a `balance` window)
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cents: Option<Triple>,
}

#[derive(Debug, Serialize)]
pub struct AdvanceVsDue {
    pub informational: bool,
    pub withheld_cents: i64,
    pub paid_cents: i64,
    pub advanced_cents: i64,
    pub due_cents: i64,
    /// due minus advanced: positive owed, negative a refund expected
    pub difference_cents: i64,
    /// `owed`, `refund` or `settled`
    pub direction: &'static str,
}

#[derive(Debug, Serialize)]
pub struct Reserve {
    /// `max(expected, 0.5 * (expected + high))` of the positive balance (the planned amount of 5.4)
    pub planned_cents: i64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub due_by: Option<String>,
    pub months_left: i64,
    /// the planned amount spread over the months left, rounded up; none when there is no date to pay by
    #[serde(skip_serializing_if = "Option::is_none")]
    pub monthly_cents: Option<i64>,
}

#[derive(Debug, Serialize)]
pub struct Proposal {
    pub kind: String,
    pub base_cents: i64,
    pub state: String,
}

#[derive(Debug, Serialize)]
pub struct CarryForward {
    pub kind: String,
    pub loss_cents: i64,
    pub years: u8,
}

#[derive(Debug, Serialize)]
pub struct EstimateResult {
    pub estimate: bool,
    pub disclaimer: &'static str,
    /// a proposal for the person to read: nothing is filed, nothing is written
    pub proposals_only: bool,
    pub pack: PackRef,
    pub currency: String,
    pub liability_cents: Triple,
    pub balance_cents: Triple,
    pub advance_vs_due: AdvanceVsDue,
    pub reserve: Reserve,
    pub breakdown: Vec<Line>,
    pub deductions_applied: Vec<Applied>,
    pub credits: Vec<CreditLine>,
    pub regimes: Vec<RegimeUse>,
    pub schedule: Vec<ScheduleItem>,
    pub carry_forward: Vec<CarryForward>,
    /// the weakest confidence among the rules that contributed
    #[serde(skip_serializing_if = "Option::is_none")]
    pub lowest_confidence: Option<Confidence>,
    pub at_risk_rules: Vec<String>,
    pub skipped_unknown: Vec<String>,
    pub not_modelled: Vec<super::pack::Gap>,
    pub proposals_ignored: Vec<Proposal>,
    pub warnings: Vec<String>,
}

// ── arithmetic ───────────────────────────────────────────────────────────────────

/// `x * bp / 10000`, half up (amounts are never negative here).
fn mul_bp(x: i64, bp: u32) -> i64 {
    ((x as i128 * bp as i128 + 5_000) / 10_000) as i64
}

/// `n / d` rounded half away from zero, whatever the signs (the old `(n + d / 2) / d` truncated a negative numerator toward zero: -5/4 gave 0).
/// Today every base is non-negative (losses go to the carry-forward); the rule holds anyway if that ever changes. `d` is never zero.
fn div_round(n: i128, d: i128) -> i64 {
    debug_assert!(d != 0);
    let (an, ad) = (n.unsigned_abs(), d.unsigned_abs());
    let q = ((an + ad / 2) / ad) as i128;
    (if (n < 0) != (d < 0) { -q } else { q }) as i64
}

fn at<T: Copy>(d: &Dated<T>, day: i32) -> Option<T> {
    match d {
        Dated::Fixed(v) => Some(*v),
        Dated::ByDate(list) => list.iter().find_map(|p| {
            let from = date::parse("", &p.from).ok()?;
            let to = match &p.to {
                Some(t) => date::parse("", t).ok()?,
                None => i32::MAX,
            };
            (from <= day && day <= to).then_some(p.value)
        }),
    }
}

fn bracket_tax(brackets: &[Bracket], x: i64) -> i64 {
    let mut tax: i128 = 0;
    let mut lower: i64 = 0;
    for b in brackets {
        let top = b.up_to_cents.unwrap_or(i64::MAX);
        if x > lower {
            let slice = x.min(top) - lower;
            tax += slice as i128 * b.rate_bp as i128;
        }
        if x <= top {
            break;
        }
        lower = top;
    }
    div_round(tax, 10_000)
}

fn taper(x: i64, full_until: i64, zero_from: i64, max: i64, floor: i64) -> i64 {
    if x <= full_until {
        max
    } else if x >= zero_from {
        floor
    } else {
        floor
            + div_round(
                (max - floor) as i128 * (zero_from - x) as i128,
                (zero_from - full_until) as i128,
            )
    }
}

// ── the calculation proper ───────────────────────────────────────────────────────

#[derive(Clone, Copy, PartialEq, Eq)]
enum Scenario {
    Low,
    Expected,
    High,
}

#[derive(Clone)]
enum RegimeKind {
    Abatement(u32),
    Actual,
    Flat(u32),
}

struct Item {
    day: i32,
    cents: i64,
}

#[derive(Default)]
struct Run {
    liability: i64,
    withheld: i64,
    breakdown: Vec<Line>,
    applied: Vec<Applied>,
    credits: Vec<CreditLine>,
    regimes: Vec<RegimeUse>,
    carry: Vec<CarryForward>,
    used: BTreeSet<String>,
    warnings: Vec<String>,
}

struct Engine<'a> {
    pack: &'a Pack,
    p: &'a EstimateParams,
    year_end: i32,
    situation: Option<String>,
}

fn situation_ok(rule_situation: &Option<String>, household: &Option<String>) -> bool {
    match rule_situation {
        None => true,
        Some(s) => household.as_deref() == Some(s.as_str()),
    }
}

impl<'a> Engine<'a> {
    fn rules(&self) -> impl Iterator<Item = &'a Rule> {
        let pack: &'a Pack = self.pack;
        pack.rules
            .iter()
            .filter(|r| r.confidence() != Confidence::Unknown)
    }

    fn line(&self, run: &mut Run, r: &Rule, effect: &'static str, cents: i64) {
        run.used.insert(r.id.clone());
        run.breakdown.push(Line {
            rule: r.id.clone(),
            primitive: r.rule.name(),
            effect,
            cents,
            confidence: r.confidence(),
            source: r.source.clone(),
            at_risk: r.pending_law.is_some(),
        });
    }

    fn compute(&self, scen: Scenario) -> Result<Run> {
        let mut run = Run::default();
        let pack = self.pack;
        if pack.mode == Mode::FlatTax {
            return self.compute_flat(scen, pack.flat_tax.as_ref().expect("validated"));
        }

        // regimes and selections of the pack
        let mut regimes: BTreeMap<&str, RegimeKind> = BTreeMap::new();
        let mut selections: BTreeMap<&str, (&Rule, i64, &str, &str)> = BTreeMap::new();
        for r in self.rules() {
            match &r.rule {
                Primitive::RegimeFlatAbatement {
                    regime,
                    abatement_bp,
                } => {
                    regimes.insert(regime, RegimeKind::Abatement(*abatement_bp));
                }
                Primitive::RegimeActualCosts { regime } => {
                    regimes.insert(regime, RegimeKind::Actual);
                }
                Primitive::RegimeFlatTax { regime, rate_bp } => {
                    regimes.insert(regime, RegimeKind::Flat(*rate_bp));
                }
                Primitive::RegimeSelection {
                    income_base,
                    threshold_cents,
                    below,
                    above,
                    ..
                } => {
                    selections.insert(income_base, (r, *threshold_cents, below, above));
                }
                _ => {}
            }
        }

        // incomes
        let gross_of = |i: &Income| -> i64 {
            match scen {
                Scenario::Low => i.gross_low_cents.unwrap_or(i.gross_cents),
                Scenario::Expected => i.gross_cents,
                Scenario::High => i.gross_high_cents.unwrap_or(i.gross_cents),
            }
        };
        let mut gross_by_kind: BTreeMap<&str, i64> = BTreeMap::new();
        for i in &self.p.incomes {
            *gross_by_kind.entry(i.kind.as_str()).or_default() += gross_of(i);
        }
        let mut bases: BTreeMap<String, i64> = BTreeMap::new();
        let mut net_by_kind: BTreeMap<&str, i64> = BTreeMap::new();
        let mut pool_kinds: BTreeSet<&str> = BTreeSet::new();
        let mut flat_gross: i64 = 0;
        let mut flat_taxes: Vec<(String, i64)> = Vec::new();
        for (idx, i) in self.p.incomes.iter().enumerate() {
            let gross = gross_of(i);
            let (regime, reason) = match &i.regime {
                Some(name) => {
                    if !regimes.contains_key(name.as_str()) {
                        return bad(
                            format!("incomes[{idx}].regime"),
                            "names a regime the pack does not define (or one it leaves unapplied)",
                        );
                    }
                    (Some(name.as_str()), "input")
                }
                None => match selections.get(i.kind.as_str()) {
                    Some((r, threshold, below, above)) => {
                        let total = gross_by_kind[i.kind.as_str()];
                        let pick = if total <= *threshold { *below } else { *above };
                        run.used.insert(r.id.clone()); // a selection has no amount: it only counts as used
                        if regimes.contains_key(pick) {
                            (Some(pick), "selection")
                        } else {
                            run.warnings.push(format!("the regime `{pick}` is not applied (unknown confidence): the ordinary treatment is used for `{}`", i.kind));
                            (None, "default")
                        }
                    }
                    None => (None, "default"),
                },
            };
            let (net, flat) = match regime.and_then(|n| regimes.get(n).map(|k| (n, k))) {
                Some((n, RegimeKind::Abatement(bp))) => {
                    self.mark_used(&mut run, n);
                    (gross - mul_bp(gross, *bp), None)
                }
                Some((n, RegimeKind::Actual)) => {
                    self.mark_used(&mut run, n);
                    (gross - i.costs_cents, None)
                }
                Some((n, RegimeKind::Flat(bp))) => {
                    self.mark_used(&mut run, n);
                    (gross, Some((n.to_string(), mul_bp(gross, *bp))))
                }
                None => (gross - i.costs_cents, None),
            };
            run.regimes.push(RegimeUse {
                kind: i.kind.clone(),
                regime: regime.unwrap_or("ordinary").to_string(),
                reason,
            });
            run.withheld += i.withheld_cents;
            match flat {
                Some((name, tax)) => {
                    flat_gross += gross;
                    flat_taxes.push((name, tax));
                    *bases.entry(i.kind.clone()).or_default() += gross;
                }
                None => {
                    pool_kinds.insert(i.kind.as_str());
                    *net_by_kind.entry(i.kind.as_str()).or_default() += net;
                }
            }
        }
        let mut pool: i64 = 0;
        for (k, net) in &net_by_kind {
            if *net >= 0 {
                pool += *net;
                *bases.entry((*k).to_string()).or_default() += *net;
            } else {
                let years = self.rules().find_map(|r| match &r.rule {
                    Primitive::LossCarryForward { base, years } if base.as_str() == *k => {
                        Some((r, *years))
                    }
                    _ => None,
                });
                match years {
                    Some((r, y)) => {
                        run.used.insert(r.id.clone());
                        run.carry.push(CarryForward {
                            kind: (*k).to_string(),
                            loss_cents: -*net,
                            years: y,
                        });
                    }
                    None => run
                        .warnings
                        .push(format!("a loss on `{k}` is not offset against other income and the pack has no carry-forward for it")),
                }
            }
        }

        // confirmed declared items, by kind; clamps on named amounts
        let mut items: BTreeMap<String, Vec<Item>> = BTreeMap::new();
        for (idx, d) in self.p.declared.iter().enumerate() {
            if d.state.as_deref() != Some("confirmed") {
                continue;
            }
            let day = match &d.date {
                Some(s) => date::parse(&format!("declared[{idx}].date"), s)?,
                None => self.year_end,
            };
            items.entry(d.kind.clone()).or_default().push(Item {
                day,
                cents: d.base_cents,
            });
        }
        for v in items.values_mut() {
            v.sort_by_key(|i| i.day);
        }
        for (k, v) in &items {
            *bases.entry(k.clone()).or_default() += v.iter().map(|i| i.cents).sum::<i64>();
        }
        for r in self.rules() {
            if let Primitive::Clamp {
                base,
                floor_cents,
                cap_cents,
            } = &r.rule
                && let Some(v) = bases.get_mut(base)
            {
                let before = *v;
                if let Some(f) = floor_cents {
                    *v = (*v).max(*f);
                }
                if let Some(c) = cap_cents {
                    *v = (*v).min(*c);
                }
                if *v != before {
                    run.used.insert(r.id.clone());
                }
            }
        }

        // reliefs (deductions from the base, reductions, credits), overflow before its target, group ceilings on the effect
        let reliefs: Vec<&Rule> = self
            .rules()
            .filter(|r| matches!(r.rule, Primitive::Relief { .. }))
            .collect();
        let mut group_left: BTreeMap<&str, i64> = BTreeMap::new();
        for r in self.rules() {
            if let Primitive::GroupCeiling {
                group,
                ceiling_cents,
            } = &r.rule
            {
                group_left.insert(group, at(ceiling_cents, self.year_end).unwrap_or(0));
            }
        }
        let order = relief_order(&reliefs);
        let mut extra: BTreeMap<&str, i64> = BTreeMap::new();
        let mut ded_total = 0i64;
        let mut reductions: Vec<(&Rule, String, i64)> = Vec::new();
        for r in order {
            let Primitive::Relief {
                relief,
                base,
                rate_bp,
                ceiling_cents,
                floor_cents,
                group,
                overflow_to,
                ..
            } = &r.rule
            else {
                continue;
            };
            // the items of this relief: confirmed declared items of the kind, or an amount the calculation itself holds
            let mut its: Vec<Item> = items
                .get(base.as_str())
                .map(|v| {
                    v.iter()
                        .map(|i| Item {
                            day: i.day,
                            cents: i.cents,
                        })
                        .collect()
                })
                .unwrap_or_default();
            if its.is_empty()
                && let Some(v) = bases.get(base.as_str())
                && *v > 0
                && net_by_kind.contains_key(base.as_str())
            {
                its.push(Item {
                    day: self.year_end,
                    cents: *v,
                });
            }
            if let Some(e) = extra.get(r.id.as_str()).filter(|e| **e > 0) {
                its.push(Item {
                    day: self.year_end,
                    cents: *e,
                });
            }
            its.sort_by_key(|i| i.day);
            let total_base: i64 = its.iter().map(|i| i.cents).sum();
            if total_base == 0 {
                continue;
            }
            let floor = floor_cents.unwrap_or(0);
            let (mut cum, mut elig) = (0i64, 0i64);
            for it in &its {
                cum += it.cents;
                let after_floor = (cum - floor).max(0);
                let ceiling = match ceiling_cents {
                    Some(c) => at(c, it.day).unwrap_or(0),
                    None => i64::MAX,
                };
                elig = elig.max(after_floor.min(ceiling));
            }
            let after_floor = (cum - floor).max(0);
            if let Some(target) = overflow_to
                && after_floor > elig
            {
                *extra.entry(target.as_str()).or_default() += after_floor - elig;
            }
            let rate = at(rate_bp, self.year_end).unwrap_or(0);
            let mut effect = mul_bp(elig, rate);
            if let Some(g) = group {
                let left = group_left.entry(g.as_str()).or_insert(0);
                let allowed = effect.min(*left);
                *left -= allowed;
                effect = allowed;
            }
            run.applied.push(Applied {
                rule: r.id.clone(),
                kind: base.clone(),
                base_cents: total_base,
                eligible_cents: elig,
                effect_cents: effect,
                relief: *relief,
            });
            match relief {
                ReliefKind::DeductionFromBase => {
                    ded_total += effect;
                    self.line(&mut run, r, "deduction", effect);
                }
                ReliefKind::TaxReduction => reductions.push((r, base.clone(), effect)),
                ReliefKind::RefundableCredit => {
                    self.line(&mut run, r, "credit", effect);
                    run.credits.push(CreditLine {
                        rule: r.id.clone(),
                        kind: base.clone(),
                        cents: effect,
                        refundable: true,
                        lost_cents: 0,
                    });
                }
            }
        }
        let taxable = (pool - ded_total).max(0);
        let reference = pool + flat_gross;

        // value of a named base
        let value = |name: &str, gross_tax: i64| -> i64 {
            match name {
                "taxable_income" => taxable,
                "reference_income" => reference,
                "gross_tax" => gross_tax,
                other => bases.get(other).copied().unwrap_or(0),
            }
        };

        // brackets, with the household divisor of the same base
        let mut gross_tax = 0i64;
        for r in self.rules() {
            let Primitive::BracketSchedule { base, brackets } = &r.rule else {
                continue;
            };
            let x = value(base, 0);
            let divisor = self.divisor_for(base);
            let tax = match divisor {
                Some((dr, parts, cap)) => {
                    run.used.insert(dr.id.clone());
                    let members = self.members();
                    let base_parts = parts.first().map(|p| p.parts_x100).unwrap_or(100) as i128;
                    let my_parts = pick_parts(parts, members) as i128;
                    let tax_with = |p: i128| -> i64 {
                        let per = div_round(x as i128 * 100, p);
                        div_round(bracket_tax(brackets, per) as i128 * p, 100)
                    };
                    let t = tax_with(my_parts);
                    match cap {
                        Some(c) if my_parts > base_parts => {
                            let benefit = tax_with(base_parts) - t;
                            let allowed = div_round(c as i128 * (my_parts - base_parts), 100);
                            if benefit > allowed {
                                tax_with(base_parts) - allowed
                            } else {
                                t
                            }
                        }
                        _ => t,
                    }
                }
                None => bracket_tax(brackets, x),
            };
            gross_tax += tax;
            self.line(&mut run, r, "tax", tax);
        }

        // tapers (reductions of the tax), then the reliefs that reduce the tax, in the pack's order; never below zero
        let mut remaining = gross_tax;
        for r in self.rules() {
            let Primitive::Taper {
                income_base,
                full_until_cents,
                zero_from_cents,
                max_cents,
                floor_cents,
                situation,
                ..
            } = &r.rule
            else {
                continue;
            };
            if !situation_ok(situation, &self.situation) {
                continue;
            }
            let amount = taper(
                value(income_base, gross_tax),
                *full_until_cents,
                *zero_from_cents,
                *max_cents,
                *floor_cents,
            );
            let applied = amount.min(remaining);
            remaining -= applied;
            if amount > 0 {
                self.line(&mut run, r, "reduction", applied);
                run.credits.push(CreditLine {
                    rule: r.id.clone(),
                    kind: income_base.clone(),
                    cents: applied,
                    refundable: false,
                    lost_cents: amount - applied,
                });
            }
        }
        for (r, kind, amount) in &reductions {
            let applied = (*amount).min(remaining);
            remaining -= applied;
            if *amount > 0 {
                self.line(&mut run, r, "reduction", applied);
                run.credits.push(CreditLine {
                    rule: r.id.clone(),
                    kind: kind.clone(),
                    cents: applied,
                    refundable: false,
                    lost_cents: amount - applied,
                });
            }
        }
        let net_income_tax = remaining;

        // flat taxes of separate regimes
        let flat_total: i64 = flat_taxes.iter().map(|(_, t)| *t).sum();
        for (name, tax) in &flat_taxes {
            run.breakdown.push(Line {
                rule: name.clone(),
                primitive: "regime_flat_tax",
                effect: "flat_tax",
                cents: *tax,
                confidence: self
                    .rules()
                    .find(|r| regime_name(r) == Some(name.as_str()))
                    .map(Rule::confidence)
                    .unwrap_or(Confidence::Unverified),
                source: self
                    .rules()
                    .find(|r| regime_name(r) == Some(name.as_str()))
                    .and_then(|r| r.source.clone()),
                at_risk: self
                    .rules()
                    .any(|r| regime_name(r) == Some(name.as_str()) && r.pending_law.is_some()),
            });
        }

        // local surcharges
        let mut surcharge_total = 0i64;
        for r in self.rules() {
            let Primitive::SurchargeTable {
                level,
                base,
                entries,
                default_rate_bp,
            } = &r.rule
            else {
                continue;
            };
            let code = match level {
                Level::Region => self.p.residence.region.as_deref(),
                Level::Municipality => self.p.residence.municipality.as_deref(),
            };
            let Some(code) = code else {
                run.warnings.push(format!(
                    "`{}`: no {} given, so no local surcharge is computed",
                    r.id,
                    match level {
                        Level::Region => "region",
                        Level::Municipality => "municipality",
                    }
                ));
                continue;
            };
            let x = value(base, gross_tax);
            let amount = match entries.iter().find(|e| e.code == code) {
                Some(e) => match e.exemption_cents {
                    // a threshold that works as a cliff: below it nothing, above it the whole base
                    Some(ex) if x <= ex => 0,
                    _ => mul_bp(x, e.rate_bp),
                },
                None => match default_rate_bp {
                    Some(d) => mul_bp(x, *d),
                    None => {
                        run.warnings.push(format!("`{}`: the code `{code}` is not in the table, so no local surcharge is computed", r.id));
                        0
                    }
                },
            };
            surcharge_total += amount;
            if amount != 0 {
                self.line(&mut run, r, "surcharge", amount);
            }
        }

        // levies at a flat rate on a named base
        let mut levy_total = 0i64;
        for r in self.rules() {
            let Primitive::FlatRate { base, rate_bp } = &r.rule else {
                continue;
            };
            let x = value(base, gross_tax);
            let amount = mul_bp(x, at(rate_bp, self.year_end).unwrap_or(0));
            if amount != 0 {
                levy_total += amount;
                self.line(&mut run, r, "levy", amount);
            }
        }

        let credit_total: i64 = run
            .credits
            .iter()
            .filter(|c| c.refundable)
            .map(|c| c.cents)
            .sum();
        run.liability = net_income_tax + flat_total + surcharge_total + levy_total - credit_total;
        Ok(run)
    }

    fn mark_used(&self, run: &mut Run, regime: &str) {
        if let Some(r) = self.rules().find(|r| regime_name(r) == Some(regime)) {
            run.used.insert(r.id.clone());
        }
    }

    /// The custom flat-tax mode: one rate on the pool after an allowance.
    fn compute_flat(&self, scen: Scenario, f: &FlatTax) -> Result<Run> {
        let mut run = Run::default();
        let mut pool = 0i64;
        for i in &self.p.incomes {
            let gross = match scen {
                Scenario::Low => i.gross_low_cents.unwrap_or(i.gross_cents),
                Scenario::Expected => i.gross_cents,
                Scenario::High => i.gross_high_cents.unwrap_or(i.gross_cents),
            };
            pool += gross - i.costs_cents;
            run.withheld += i.withheld_cents;
            run.regimes.push(RegimeUse {
                kind: i.kind.clone(),
                regime: "flat_tax".into(),
                reason: "default",
            });
        }
        let base = (pool - f.allowance_cents).max(0);
        let tax = mul_bp(base, f.rate_bp);
        run.liability = tax;
        run.breakdown.push(Line {
            rule: "flat_tax".into(),
            primitive: "flat_tax",
            effect: "tax",
            cents: tax,
            confidence: Confidence::Unverified,
            source: None,
            at_risk: false,
        });
        if !self.p.declared.is_empty() {
            run.warnings
                .push("a flat-tax set has no reliefs: declared items are not used".into());
        }
        Ok(run)
    }

    fn members(&self) -> u8 {
        self.p
            .household
            .members
            .unwrap_or(match self.situation.as_deref() {
                Some("couple") => 2,
                _ => 1,
            })
    }

    /// The household table for a base: the one for this situation, else the one for everyone.
    fn divisor_for(&self, base: &str) -> Option<(&'a Rule, &'a [HouseholdPart], Option<i64>)> {
        let mut generic = None;
        for r in self.rules() {
            if let Primitive::HouseholdDivisor {
                base: b,
                situation,
                parts,
                benefit_cap_per_part_cents,
            } = &r.rule
                && b == base
            {
                match situation {
                    Some(s) if self.situation.as_deref() == Some(s.as_str()) => {
                        return Some((r, parts.as_slice(), *benefit_cap_per_part_cents));
                    }
                    None => generic = Some((r, parts.as_slice(), *benefit_cap_per_part_cents)),
                    _ => {}
                }
            }
        }
        generic
    }
}

fn regime_name(r: &Rule) -> Option<&str> {
    match &r.rule {
        Primitive::RegimeFlatAbatement { regime, .. }
        | Primitive::RegimeActualCosts { regime }
        | Primitive::RegimeFlatTax { regime, .. } => Some(regime),
        _ => None,
    }
}

/// The parts of a household of `members`: the exact size, else the nearest table row (below the first, the first; above the last, the last).
fn pick_parts(parts: &[HouseholdPart], members: u8) -> u32 {
    parts
        .iter()
        .rev()
        .find(|p| p.members <= members)
        .or(parts.first())
        .map(|p| p.parts_x100)
        .unwrap_or(100)
}

/// Reliefs in the pack's order, except that a relief that overflows into another goes first.
fn relief_order<'a>(reliefs: &[&'a Rule]) -> Vec<&'a Rule> {
    let targets: BTreeMap<&str, &str> = reliefs
        .iter()
        .filter_map(|r| match &r.rule {
            Primitive::Relief {
                overflow_to: Some(t),
                ..
            } => Some((r.id.as_str(), t.as_str())),
            _ => None,
        })
        .collect();
    let mut done: BTreeSet<&str> = BTreeSet::new();
    let mut out: Vec<&Rule> = Vec::new();
    while out.len() < reliefs.len() {
        let before = out.len();
        for r in reliefs {
            if done.contains(r.id.as_str()) {
                continue;
            }
            // wait while some other, unprocessed relief overflows into this one
            let blocked = targets
                .iter()
                .any(|(src, t)| *t == r.id.as_str() && !done.contains(src));
            if !blocked {
                done.insert(r.id.as_str());
                out.push(r);
            }
        }
        if out.len() == before {
            // a cycle is refused by the loader; this keeps the loop finite whatever happens
            for r in reliefs {
                if done.insert(r.id.as_str()) {
                    out.push(r);
                }
            }
        }
    }
    out
}

// ── entry point ──────────────────────────────────────────────────────────────────

fn validate(p: &EstimateParams) -> Result<(i32, i32)> {
    if p.packs.is_empty() || p.packs.len() > MAX_PACKS {
        return bad("packs", "1 to 64 parameter sets");
    }
    if p.incomes.is_empty()
        || p.incomes.len() > MAX_ITEMS
        || p.declared.len() > MAX_ITEMS
        || p.payments.len() > MAX_ITEMS
    {
        return Err(EngineError::too_large(
            "incomes",
            "at least one income, and at most 5000 items of each list",
        ));
    }
    let cents = |path: String, v: i64| -> Result<()> {
        if (0..=MAX_CENTS).contains(&v) {
            Ok(())
        } else {
            bad(path, "an amount is between 0 and 10^14 cents")
        }
    };
    for (i, x) in p.incomes.iter().enumerate() {
        if !ident_ok(&x.kind) {
            return bad(
                format!("incomes[{i}].kind"),
                "1-64 characters of a-z, 0-9 and _",
            );
        }
        cents(format!("incomes[{i}].gross_cents"), x.gross_cents)?;
        cents(format!("incomes[{i}].costs_cents"), x.costs_cents)?;
        cents(format!("incomes[{i}].withheld_cents"), x.withheld_cents)?;
        for (name, v) in [
            ("gross_low_cents", x.gross_low_cents),
            ("gross_high_cents", x.gross_high_cents),
        ] {
            if let Some(v) = v {
                cents(format!("incomes[{i}].{name}"), v)?;
            }
        }
        let lo = x.gross_low_cents.unwrap_or(x.gross_cents);
        let hi = x.gross_high_cents.unwrap_or(x.gross_cents);
        if lo > x.gross_cents || x.gross_cents > hi {
            return bad(format!("incomes[{i}]"), "low <= expected <= high");
        }
    }
    for (i, x) in p.declared.iter().enumerate() {
        if !ident_ok(&x.kind) {
            return bad(
                format!("declared[{i}].kind"),
                "1-64 characters of a-z, 0-9 and _",
            );
        }
        cents(format!("declared[{i}].base_cents"), x.base_cents)?;
        if let Some(d) = &x.date {
            date::parse(&format!("declared[{i}].date"), d)?;
        }
    }
    for (i, x) in p.payments.iter().enumerate() {
        date::parse(&format!("payments[{i}].date"), &x.date)?;
        cents(format!("payments[{i}].cents"), x.cents)?;
        if !matches!(
            x.kind.as_str(),
            "withholding" | "instalment" | "balance" | "refund"
        ) {
            return bad(
                format!("payments[{i}].kind"),
                "withholding, instalment, balance or refund",
            );
        }
    }
    if let Some(s) = &p.household.situation
        && !ident_ok(s)
    {
        return bad("household.situation", "1-64 characters of a-z, 0-9 and _");
    }
    if matches!(p.household.members, Some(0)) {
        return bad("household.members", "a household has at least one member");
    }
    let today = date::parse("today", &p.today)?;
    let year_end = date::days_from_civil(p.tax_year as i32, 12, 31);
    Ok((today, year_end))
}

fn window(year: i32, md: &str) -> String {
    let m: u32 = md[..2].parse().unwrap_or(1);
    let d: u32 = md[3..].parse().unwrap_or(1);
    // 29 February in a year that has none is read as 28 February
    let dmax = date::days_in_month(year, m);
    format!("{year:04}-{m:02}-{:02}", d.min(dmax))
}

pub fn estimate(p: &EstimateParams) -> Result<EstimateResult> {
    let (today, year_end) = validate(p)?;
    let mut docs = Vec::with_capacity(p.packs.len());
    for (i, v) in p.packs.iter().enumerate() {
        docs.push(load_value(v.clone()).map_err(|mut e| {
            e.path = Some(match e.path.take() {
                Some(x) if !x.is_empty() => format!("packs[{i}].{x}"),
                _ => format!("packs[{i}]"),
            });
            e
        })?);
    }
    let mut set = PackSet::new();
    for (i, d) in docs.into_iter().enumerate() {
        set.add(d).map_err(|e| e.at(format!("packs[{i}]")))?;
    }
    let shipped = Selector {
        country: &p.country,
        tax_year: p.tax_year,
        pin: p.pin,
        custom_owner: None,
    };
    let custom = p.custom_owner.as_deref().map(|o| Selector {
        country: &p.country,
        tax_year: p.tax_year,
        pin: p.pin,
        custom_owner: Some(o),
    });
    let (pack, used) = if p.use_custom {
        match &custom {
            Some(c) => (set.resolve(c)?, "custom"),
            None => {
                return bad(
                    "custom_owner",
                    "`use_custom` needs the owner of the custom set",
                );
            }
        }
    } else {
        match set.resolve(&shipped) {
            Ok(pk) => (pk, "pack"),
            Err(e) if e.code == "no_pack" => match custom.as_ref().map(|c| set.resolve(c)) {
                Some(Ok(pk)) => (pk, "custom_fallback"),
                _ => return Err(e),
            },
            Err(e) => return Err(e),
        }
    };

    let situation = p.household.situation.clone();
    let eng = Engine {
        pack,
        p,
        year_end,
        situation: situation.clone(),
    };
    let low = eng.compute(Scenario::Low)?;
    let high = eng.compute(Scenario::High)?;
    let mut exp = eng.compute(Scenario::Expected)?;

    if situation.is_none()
        && pack.rules.iter().any(|r| {
            matches!(
                &r.rule,
                Primitive::HouseholdDivisor {
                    situation: Some(_),
                    ..
                } | Primitive::Taper {
                    situation: Some(_),
                    ..
                }
            )
        })
    {
        exp.warnings.push(
            "no household situation given: the rules for a specific situation are not applied"
                .into(),
        );
    }

    // what was advanced
    let mut withheld = exp.withheld;
    let mut paid = 0i64;
    for pm in &p.payments {
        match pm.kind.as_str() {
            "withholding" => withheld += pm.cents,
            "instalment" | "balance" => paid += pm.cents,
            _ => paid -= pm.cents, // a refund received
        }
    }
    let balance = |liab: i64| liab - withheld - paid;
    let liability = Triple {
        low: low.liability,
        expected: exp.liability,
        high: high.liability,
    };
    let bal = Triple {
        low: balance(low.liability),
        expected: balance(exp.liability),
        high: balance(high.liability),
    };
    let advanced = withheld + paid;
    let diff = exp.liability - advanced;
    let advance = AdvanceVsDue {
        informational: true,
        withheld_cents: withheld,
        paid_cents: paid,
        advanced_cents: advanced,
        due_cents: exp.liability,
        difference_cents: diff,
        direction: match diff {
            d if d > 0 => "owed",
            d if d < 0 => "refund",
            _ => "settled",
        },
    };

    // the calendar of the pack, and the date the reserve aims at
    let mut schedule: Vec<ScheduleItem> = Vec::new();
    for r in eng.rules() {
        let Primitive::Calendar { events } = &r.rule else {
            continue;
        };
        for e in events {
            if let (Some(z), Some(rz)) = (&e.zone, &p.residence.zone)
                && z != rz
            {
                continue;
            }
            schedule.push(schedule_item(e, p.tax_year as i32, bal));
        }
    }
    let planned = {
        let e = bal.expected;
        if e <= 0 {
            0
        } else {
            e.max(div_round((e + bal.high.max(e)) as i128, 2))
        }
    };
    let due = schedule
        .iter()
        .filter(|s| s.kind == EventKind::Balance)
        .filter_map(|s| date::parse("", &s.to).ok().map(|d| (d, s.to.clone())))
        .filter(|(d, _)| *d >= today)
        .min();
    let reserve = match &due {
        Some((d, s)) => {
            let months = ((date::month_ord(*d) - date::month_ord(today)) as i64).max(1);
            Reserve {
                planned_cents: planned,
                due_by: Some(s.clone()),
                months_left: months,
                monthly_cents: Some((planned + months - 1) / months),
            }
        }
        None => Reserve {
            planned_cents: planned,
            due_by: None,
            months_left: 0,
            monthly_cents: None,
        },
    };

    // what the person must know about the pack
    let mut skipped: Vec<String> = pack
        .rules
        .iter()
        .filter(|r| r.confidence() == Confidence::Unknown)
        .map(|r| r.id.clone())
        .collect();
    skipped.sort();
    let at_risk: Vec<String> = pack
        .rules
        .iter()
        .filter(|r| r.pending_law.is_some() && exp.used.contains(&r.id))
        .map(|r| r.id.clone())
        .collect();
    let lowest = pack
        .rules
        .iter()
        .filter(|r| exp.used.contains(&r.id))
        .map(Rule::confidence)
        .max();
    let mut proposals = Vec::new();
    for d in &p.declared {
        let state = d.state.clone().unwrap_or_else(|| "proposed".into());
        if state != "confirmed" {
            proposals.push(Proposal {
                kind: d.kind.clone(),
                base_cents: d.base_cents,
                state,
            });
        }
    }
    if pack.origin == Origin::Custom {
        exp.warnings
            .push("custom, unverified: the person's own parameters, not reviewed".into());
    }
    if used == "custom_fallback" {
        exp.warnings.push(
            "no shipped parameter set for this country and year: the person's custom set is used"
                .into(),
        );
    }
    Ok(EstimateResult {
        estimate: true,
        disclaimer: DISCLAIMER,
        proposals_only: true,
        pack: PackRef {
            country: pack.country.clone(),
            tax_year: pack.tax_year,
            version: pack.version,
            as_of: pack.as_of.clone(),
            origin: pack.origin,
            label: pack.label(),
            used,
        },
        currency: pack.currency.clone(),
        liability_cents: liability,
        balance_cents: bal,
        advance_vs_due: advance,
        reserve,
        breakdown: exp.breakdown,
        deductions_applied: exp
            .applied
            .into_iter()
            .filter(|a| a.effect_cents > 0 || a.base_cents > 0)
            .collect(),
        credits: exp.credits,
        regimes: exp.regimes,
        schedule,
        carry_forward: exp.carry,
        lowest_confidence: lowest,
        at_risk_rules: at_risk,
        skipped_unknown: skipped,
        not_modelled: pack.gaps.clone(),
        proposals_ignored: proposals,
        warnings: exp.warnings,
    })
}

fn schedule_item(e: &CalendarEvent, tax_year: i32, bal: Triple) -> ScheduleItem {
    let year = tax_year + e.year_offset as i32;
    ScheduleItem {
        kind: e.kind,
        from: window(year, &e.from),
        to: window(year, &e.to),
        estimated: e.estimated,
        zone: e.zone.clone(),
        cents: (e.kind == EventKind::Balance).then_some(bal),
    }
}

#[cfg(test)]
mod div_round_tests {
    use super::div_round;

    #[test]
    fn rounds_half_away_from_zero_for_every_sign() {
        assert_eq!(div_round(5, 4), 1);
        assert_eq!(div_round(6, 4), 2); // 1.5 -> 2
        assert_eq!(div_round(7, 4), 2);
        assert_eq!(div_round(-5, 4), -1); // was 0
        assert_eq!(div_round(-6, 4), -2);
        assert_eq!(div_round(-7, 4), -2);
        assert_eq!(div_round(5, -4), -1);
        assert_eq!(div_round(-5, -4), 1);
        assert_eq!(div_round(0, 7), 0);
        assert_eq!(div_round(-1, 3), 0); // -0.33 -> 0
        assert_eq!(div_round(-2, 3), -1);
    }

    #[test]
    fn non_negative_results_are_those_of_the_old_formula() {
        for n in 0..400i128 {
            for d in 1..13i128 {
                assert_eq!(div_round(n, d), ((n + d / 2) / d) as i64, "{n}/{d}");
            }
        }
    }
}
