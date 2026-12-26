// SPDX-License-Identifier: MPL-2.0
//! The typed shape of a parameter pack and the one entry point that builds it from text.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::error::{EngineError, Result};

pub const PACK_SCHEMA: &str = "eri.fiscale.pack/1";
/// What the screen prints for a person-owned set (27.2).
pub const CUSTOM_LABEL: &str = "custom, unverified";
/// A pack is data, not a database: bigger than this is refused before it is parsed.
pub const MAX_PACK_BYTES: usize = 4 * 1024 * 1024;

/// The whole vocabulary (27.2 and 27.2a). Keep it equal to the `primitive` enum of
/// `schemas/tax-pack-1.schema.json`: a test compares the two.
pub const PRIMITIVES: [&str; 14] = [
    "bracket_schedule",
    "flat_rate",
    "relief",
    "group_ceiling",
    "household_divisor",
    "taper",
    "surcharge_table",
    "clamp",
    "loss_carry_forward",
    "regime_flat_abatement",
    "regime_actual_costs",
    "regime_flat_tax",
    "regime_selection",
    "calendar",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Origin {
    /// shipped data, public law, reviewed by a person
    Pack,
    /// a person's own set: carries [`CUSTOM_LABEL`] and never claims to be verified
    Custom,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Confidence {
    Verified,
    Secondary,
    Unverified,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    /// brackets, reliefs, regimes... described by `rules`
    Rules,
    /// one rate on the taxable base after an allowance (27.2, the custom flat-tax mode)
    FlatTax,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    pub id: String,
    pub url: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FlatTax {
    pub rate_bp: u32,
    #[serde(default)]
    pub allowance_cents: i64,
}

/// A rule adopted but not yet in force, or challenged: the estimate says «at risk» (27.2a.9).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PendingLaw {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
    /// when it is expected to be settled, `YYYY-MM-DD`
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected: Option<String>,
}

/// A value that changes on a date inside the year (the date the expense was paid): one entry per period (27.2a.1).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DatedValue<T> {
    pub from: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub to: Option<String>,
    pub value: T,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Dated<T> {
    Fixed(T),
    ByDate(Vec<DatedValue<T>>),
}

pub type Cents = Dated<i64>;
pub type Bp = Dated<u32>;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bracket {
    /// upper edge in cents; the last bracket has none
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub up_to_cents: Option<i64>,
    pub rate_bp: u32,
}

/// The three kinds of relief stay distinct (27.2).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ReliefKind {
    /// lowers the taxable base
    DeductionFromBase,
    /// lowers the tax, never below zero
    TaxReduction,
    /// lowers the tax and the excess is paid back
    RefundableCredit,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HouseholdPart {
    pub members: u8,
    /// parts x 100 (150 = 1.5 parts)
    pub parts_x100: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Level {
    Region,
    Municipality,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SurchargeEntry {
    pub code: String,
    pub rate_bp: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exemption_cents: Option<i64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EventKind {
    Declaration,
    Balance,
    Instalment,
    Refund,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CalendarEvent {
    pub kind: EventKind,
    /// the window, `MM-DD`, in the year `tax_year + year_offset`
    pub from: String,
    pub to: String,
    #[serde(default)]
    pub year_offset: u8,
    /// the residence zone this window is for (27.2a.8); none = everyone
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub zone: Option<String>,
    /// the official calendar of that year is not out yet (27.2a.8)
    #[serde(default)]
    pub estimated: bool,
}

/// One primitive of the closed vocabulary. The tag is `primitive`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "primitive", rename_all = "snake_case", deny_unknown_fields)]
pub enum Primitive {
    /// brackets over a named base
    BracketSchedule {
        base: String,
        brackets: Vec<Bracket>,
    },
    FlatRate {
        base: String,
        rate_bp: Bp,
    },
    /// A relief: a percentage of a base with a ceiling and a floor, of one of the three kinds. May belong to a named group with an
    /// aggregate ceiling, send what is above its ceiling to another relief (overflow), and carry the unused part forward.
    Relief {
        relief: ReliefKind,
        base: String,
        rate_bp: Bp,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        ceiling_cents: Option<Cents>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        floor_cents: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        group: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        overflow_to: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        carry_forward_years: Option<u8>,
    },
    /// the aggregate ceiling over the reliefs that name this group (27.2a.3); reliefs outside the group are not touched
    GroupCeiling {
        group: String,
        ceiling_cents: Cents,
    },
    /// tax divided by household parts, with a cap on the benefit of each extra part
    HouseholdDivisor {
        base: String,
        /// the household situation this table is for (`single`, `couple`...): data, never a branch of code. A pack may carry one
        /// divisor per situation (the shares of a lone parent and of a couple differ); none = the table for everyone
        #[serde(default, skip_serializing_if = "Option::is_none")]
        situation: Option<String>,
        parts: Vec<HouseholdPart>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        benefit_cap_per_part_cents: Option<i64>,
    },
    /// An amount that is `max_cents` up to `full_until_cents` of income and falls linearly to `floor_cents` at `zero_from_cents`:
    /// a reduction that tapers, an income-dependent amount with a floor, a phase-out when the floor is 0 (27.2a.6).
    Taper {
        income_base: String,
        full_until_cents: i64,
        zero_from_cents: i64,
        max_cents: i64,
        #[serde(default)]
        floor_cents: i64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        applies_to: Option<String>,
        /// the household situation it is for; none = everyone (see `HouseholdDivisor`)
        #[serde(default, skip_serializing_if = "Option::is_none")]
        situation: Option<String>,
    },
    /// a regional or municipal surcharge looked up by a code (27.2a.7)
    SurchargeTable {
        level: Level,
        base: String,
        entries: Vec<SurchargeEntry>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        default_rate_bp: Option<u32>,
    },
    /// a floor and a cap on a named amount
    Clamp {
        base: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        floor_cents: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        cap_cents: Option<i64>,
    },
    /// a deficit carried forward for a number of years (27.2a.2)
    LossCarryForward {
        base: String,
        years: u8,
    },
    RegimeFlatAbatement {
        regime: String,
        abatement_bp: u32,
    },
    RegimeActualCosts {
        regime: String,
    },
    RegimeFlatTax {
        regime: String,
        rate_bp: u32,
    },
    /// which regime applies, by a threshold on an income base, with the option a person exercises by a deadline (27.2a.5)
    RegimeSelection {
        income_base: String,
        threshold_cents: i64,
        below: String,
        above: String,
        /// `MM-DD`
        #[serde(default, skip_serializing_if = "Option::is_none")]
        option_deadline: Option<String>,
    },
    Calendar {
        events: Vec<CalendarEvent>,
    },
}

impl Primitive {
    pub fn name(&self) -> &'static str {
        match self {
            Primitive::BracketSchedule { .. } => "bracket_schedule",
            Primitive::FlatRate { .. } => "flat_rate",
            Primitive::Relief { .. } => "relief",
            Primitive::GroupCeiling { .. } => "group_ceiling",
            Primitive::HouseholdDivisor { .. } => "household_divisor",
            Primitive::Taper { .. } => "taper",
            Primitive::SurchargeTable { .. } => "surcharge_table",
            Primitive::Clamp { .. } => "clamp",
            Primitive::LossCarryForward { .. } => "loss_carry_forward",
            Primitive::RegimeFlatAbatement { .. } => "regime_flat_abatement",
            Primitive::RegimeActualCosts { .. } => "regime_actual_costs",
            Primitive::RegimeFlatTax { .. } => "regime_flat_tax",
            Primitive::RegimeSelection { .. } => "regime_selection",
            Primitive::Calendar { .. } => "calendar",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rule {
    pub id: String,
    /// required in a shipped pack; a custom set defaults to `unverified` and may not claim better
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub confidence: Option<Confidence>,
    /// the `id` of one of the pack's sources
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pending_law: Option<PendingLaw>,
    pub rule: Primitive,
}

impl Rule {
    /// What the estimate may rely on: a custom rule counts as `unverified`.
    pub fn confidence(&self) -> Confidence {
        self.confidence.unwrap_or(Confidence::Unverified)
    }
}

/// A rule of the law the vocabulary cannot express (yet), or a value left out on purpose. The pack says so openly: the estimate
/// prints these as «not modelled», so a missing relief is never mistaken for «no relief».
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Gap {
    pub id: String,
    pub note: String,
    /// the `id` of one of the pack's sources
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pack {
    pub schema: String,
    /// two upper-case letters; only data, never a branch of code
    pub country: String,
    pub tax_year: u16,
    pub version: u32,
    /// `YYYY-MM-DD`: the day the sources were read
    pub as_of: String,
    pub origin: Origin,
    /// whose custom set it is; required for a custom set, forbidden for a shipped pack
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub owner: Option<String>,
    /// three upper-case letters
    pub currency: String,
    pub sources: Vec<Source>,
    pub mode: Mode,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub flat_tax: Option<FlatTax>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub rules: Vec<Rule>,
    /// what the pack does not model (see [`Gap`])
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub gaps: Vec<Gap>,
}

impl Pack {
    /// «custom, unverified» for a person's own set, nothing for a shipped one.
    pub fn label(&self) -> Option<&'static str> {
        (self.origin == Origin::Custom).then_some(CUSTOM_LABEL)
    }

    /// Rules whose confidence is `unknown`, or that rest on a law not yet in force: the estimate must say so and not rely on them silently.
    pub fn needs_review(&self) -> Vec<&Rule> {
        self.rules
            .iter()
            .filter(|r| r.confidence() == Confidence::Unknown || r.pending_law.is_some())
            .collect()
    }

    /// The same parameters, whoever owns them: everything but origin and owner. A custom set equals the pack it was copied from.
    pub fn same_parameters(&self, other: &Pack) -> bool {
        let strip = |p: &Pack| {
            let mut c = p.clone();
            c.origin = Origin::Pack;
            c.owner = None;
            c
        };
        strip(self) == strip(other)
    }

    /// Canonical JSON: field order is the struct's, so the same pack always prints the same bytes.
    pub fn to_json(&self) -> String {
        serde_json::to_string(self).expect("a pack serialises")
    }
}

/// Parses and validates one pack. The only way to get a [`Pack`] from text.
pub fn load_pack(src: &str) -> Result<Pack> {
    if src.len() > MAX_PACK_BYTES {
        return Err(EngineError::too_large("", "the pack is bigger than 4 MiB"));
    }
    let v: Value = serde_json::from_str(src)
        .map_err(|e| EngineError::invalid("", format!("not valid JSON: {e}")))?;
    load_value(v)
}

pub fn load_value(v: Value) -> Result<Pack> {
    match v.get("schema").and_then(Value::as_str) {
        Some(PACK_SCHEMA) => {}
        Some(other) => {
            return Err(EngineError::new(
                "unsupported_schema",
                format!("pack schema `{other}` is not supported (expected `{PACK_SCHEMA}`)"),
            )
            .at("schema"));
        }
        None => return Err(EngineError::invalid("schema", "missing")),
    }
    // the vocabulary is closed: say so by name before serde reports a generic mismatch
    if let Some(rules) = v.get("rules").and_then(Value::as_array) {
        for (i, r) in rules.iter().enumerate() {
            if let Some(p) = r.pointer("/rule/primitive").and_then(Value::as_str)
                && !PRIMITIVES.contains(&p)
            {
                return Err(EngineError::new(
                    "unknown_primitive",
                    format!("`{p}` is not in the rule vocabulary: the pack is blocked, nothing is skipped"),
                )
                .at(format!("rules[{i}].rule.primitive")));
            }
        }
    }
    let pack: Pack = serde_json::from_value(v)
        .map_err(|e| EngineError::invalid("", format!("malformed pack: {e}")))?;
    crate::tax::validate::check(&pack)?;
    Ok(pack)
}
