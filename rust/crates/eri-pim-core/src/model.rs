// SPDX-License-Identifier: MPL-2.0
//! The domain types that mirror schema `pim` (migration `0033_pim_schema`), as the plain-file mirror carries them.
//! Cards and calendar objects are NOT here: they are raw bytes plus an index (`vcard`, `ical`).
//!
//! Ids are the integers the callers store (`bigint` identities in the schema). Dates are ISO-8601 text as written by
//! the database (`YYYY-MM-DD`, RFC 3339 for instants): this crate does not interpret them, it only refuses a file whose
//! shape or enumerations are wrong.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PersonKind {
    #[serde(rename = "self")]
    Myself,
    Member,
    /// A person outside the household: nothing is ever sent to them.
    External,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Sensitivity {
    Ordinary,
    Sensitive,
    /// An imported note without a fact marker: sensitive until a person reviews it.
    ToReview,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Frequency {
    OneTime,
    Week,
    Month,
    Year,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Role {
    Read,
    Write,
    Manage,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Source {
    Native,
    ExternalMirror,
    Import,
}

/// A share of a collection with another ERI user.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Acl {
    pub user_id: String,
    pub role: Role,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Person {
    pub id: i64,
    pub owner_scope: String,
    pub kind: PersonKind,
    pub display_name_idx: String,
    #[serde(default)]
    pub description: String,
    pub brain_user_id: Option<String>,
    pub legacy_ref: Option<String>,
    /// RFC 3339 instant when the person was retired (their last card was deleted): they and their notes stay in the mirror
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deleted_at: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PersonNote {
    pub id: i64,
    pub person_id: i64,
    /// the note text, fact header included (`brain_core.crm_facts`)
    pub body: String,
    pub sensitivity: Sensitivity,
    pub favorited: bool,
    pub legacy_ref: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Interaction {
    pub id: i64,
    pub person_id: i64,
    pub summary: String,
    pub description: String,
    pub happened_at: String,
    pub kind: String,
    pub legacy_ref: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reminder {
    pub id: i64,
    pub person_id: i64,
    pub title: String,
    pub initial_date: String,
    pub frequency_type: Frequency,
    pub frequency_number: u32,
    pub next_expected_date: Option<String>,
    pub legacy_ref: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PersonTag {
    pub person_id: i64,
    pub tag: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Relationship {
    pub id: i64,
    pub person_id: i64,
    pub other_id: i64,
    pub kind: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SpecialDate {
    pub id: i64,
    pub person_id: i64,
    pub label: String,
    pub on_date: String,
    pub yearly: bool,
}

/// Everything the Brain keeps about the people of one scope (one `brain-data/<scope>.json` file).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BrainData {
    pub scope: String,
    #[serde(default)]
    pub persons: Vec<Person>,
    #[serde(default)]
    pub notes: Vec<PersonNote>,
    #[serde(default)]
    pub interactions: Vec<Interaction>,
    #[serde(default)]
    pub reminders: Vec<Reminder>,
    #[serde(default)]
    pub tags: Vec<PersonTag>,
    #[serde(default)]
    pub relationships: Vec<Relationship>,
    #[serde(default)]
    pub special_dates: Vec<SpecialDate>,
}
