// SPDX-License-Identifier: MPL-2.0
//! The neutral records a connector produces, and the operator's mapping from the source's collections to ERI scopes.
//! A bundle is PERSONAL DATA on disk: the fetch tool writes it mode 0600 and the runbook says to delete it after the run.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub const FORMAT: u32 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SourceKind {
    /// a CardDAV / CalDAV server
    Dav,
    /// a personal-CRM REST service
    Crm,
}

/// One resource of a source collection: a vCard or an iCalendar object with its external id.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SrcItem {
    /// the external id: the href on the source
    pub id: String,
    /// the source's own ETag, when it gave one
    pub etag: Option<String>,
    /// the bytes exactly as the source served them (only valid UTF-8 is carried: the connector counts the rest)
    pub raw: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SrcCollection {
    /// the source's own key (its path); the mapping is keyed by it
    pub key: String,
    /// the principal that owns it on the source ("" when unknown)
    pub owner: String,
    pub name: String,
    pub book: bool,
    /// component set the source declared (`VEVENT`, `VTODO`, `VJOURNAL`); empty for a book or an unknown set
    pub components: Vec<String>,
    pub items: Vec<SrcItem>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SrcNote {
    pub id: i64,
    pub body: String,
    pub favorited: bool,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SrcActivity {
    pub id: i64,
    pub summary: String,
    pub description: String,
    pub happened_at: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SrcReminder {
    pub id: i64,
    pub title: String,
    pub initial_date: String,
    pub frequency_type: String,
    pub frequency_number: i32,
    pub next_expected_date: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct SrcPerson {
    /// the id the CRM used: kept as the person's id
    pub id: i64,
    /// the CRM's own UUID, which its vCard export uses as UID (the link to the address book)
    pub uuid: Option<String>,
    pub first_name: String,
    pub last_name: String,
    pub nickname: String,
    pub description: String,
    pub job: String,
    pub company: String,
    /// `YYYY-MM-DD`, or `0000-MM-DD` when the year is unknown
    pub birthdate: Option<String>,
    pub phones: Vec<String>,
    pub emails: Vec<String>,
    pub tags: Vec<String>,
    /// `true` when the CRM served an avatar URL (a placeholder: never imported; counted)
    pub has_avatar_url: bool,
    pub notes: Vec<SrcNote>,
    pub activities: Vec<SrcActivity>,
    pub reminders: Vec<SrcReminder>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Bundle {
    pub format: u32,
    pub source_id: String,
    pub kind: SourceKind,
    /// RFC 3339, given by the caller (this crate reads no clock)
    pub fetched_at: String,
    /// `http://host[:port]` the bundle was read from (empty in a bundle made before this field existed). Used only to recognise a
    /// Google-hosted source; it is never written to the report
    #[serde(default)]
    pub origin: String,
    pub collections: Vec<SrcCollection>,
    pub people: Vec<SrcPerson>,
    /// things the connector could not carry, by reason code (`not_utf8`, `too_large`, `fetch_failed`): counts only
    pub skipped: BTreeMap<String, usize>,
}

impl Bundle {
    pub fn new(source_id: &str, kind: SourceKind, fetched_at: &str) -> Bundle {
        Bundle {
            format: FORMAT,
            source_id: source_id.to_string(),
            kind,
            fetched_at: fetched_at.to_string(),
            origin: String::new(),
            collections: vec![],
            people: vec![],
            skipped: BTreeMap::new(),
        }
    }
}

/// What to do with the calendars of a Google-hosted source (`apidata.googleusercontent.com`, `www.google.com/calendar/dav`...).
/// Google calendars keep sending their invitations through Google, so by default they STAY there and are not imported.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GoogleMode {
    /// not imported: counted (`google.skipped`) and listed for review (`google_stays_on_google`)
    #[default]
    Skip,
    /// imported as a read-only copy (a mirror) because the operator asked for it; never cut over, never written back
    Mirror,
}

/// `true` when a bundle read from `origin` (or a collection at `key`) is Google's.
pub fn is_google(origin: &str, key: &str) -> bool {
    let host = origin
        .split("://")
        .last()
        .unwrap_or("")
        .split(['/', ':'])
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    let on = |d: &str| host == d || host.ends_with(&format!(".{d}"));
    on("google.com") || on("googleusercontent.com") || on("googleapis.com")
        // a bundle without an origin: Google's own path shapes
        || (host.is_empty() && (key.starts_with("/caldav/v2/") || key.starts_with("/calendar/dav/")))
}

/// Where a source collection goes.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct Target {
    /// the ERI scope that owns it (default: the mapping's `scope`)
    pub scope: Option<String>,
    pub slug: String,
    /// for a calendar that holds events AND tasks: the slug of the task list (default `<slug>-tasks`)
    pub tasks_slug: Option<String>,
    /// lower = wins a UID collision between two books of the same target
    pub priority: i32,
}

/// The operator's decisions, in a file. Nothing here is a secret.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct Mapping {
    /// names the journal rows; change it and the importer sees a new source
    pub source_id: String,
    /// the default scope (an ERI user id, lower case) that owns what is imported
    pub scope: String,
    /// source collection key -> target
    pub books: BTreeMap<String, Target>,
    pub calendars: BTreeMap<String, Target>,
    /// source principal -> ERI scope: a collection that is in neither map and whose owner is not here is NOT imported (review)
    pub owners: BTreeMap<String, String>,
    /// collections whose key or name contains one of these (case-insensitive) are not imported: the generated birthday
    /// calendars of a cloud suite are derived data (the card's BDAY is the one source)
    pub skip_collections: Vec<String>,
    /// a PHOTO URI containing one of these is a generated placeholder and is dropped
    pub avatar_markers: Vec<String>,
    /// a note that names one of these (case-insensitive) is counted as a messaging mention in the report; every note without
    /// the fact marker is `to_review` anyway
    pub messaging_markers: Vec<String>,
    /// CRM reminders and special dates that repeat a birthday are not imported when the person has one
    pub birthday_words: Vec<String>,
    /// calendars read from a Google-hosted source: `skip` (default, they stay on Google) or `mirror` (a read-only copy, on request)
    pub google: GoogleMode,
}

impl Default for Mapping {
    fn default() -> Self {
        Mapping {
            source_id: "source".into(),
            scope: String::new(),
            books: BTreeMap::new(),
            calendars: BTreeMap::new(),
            owners: BTreeMap::new(),
            skip_collections: vec!["birthday".into()],
            avatar_markers: vec!["/avatar".into()],
            messaging_markers: ["whatsapp", "telegram", "signal", "messenger", "imessage"]
                .iter()
                .map(|s| (*s).to_string())
                .collect(),
            birthday_words: [
                "birthday",
                "compleanno",
                "anniversaire",
                "geburtstag",
                "cumpleaños",
            ]
            .iter()
            .map(|s| (*s).to_string())
            .collect(),
            google: GoogleMode::Skip,
        }
    }
}
