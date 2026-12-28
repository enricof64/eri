// SPDX-License-Identifier: MPL-2.0
//! The rules the interaction and commitment routes (roadmap phase C2) apply before they write. Pure: the routes and the tests use the
//! same functions, and CI (which has no database) still runs them.
//!
//! * An interaction is a **summary and a pointer** (`external_ref`), never a copy of a message, a mail or a photo.
//! * A recorded call (`call_transcript`) exists only if a person declares they have the right to record it; an agent can never declare.
//! * A person flagged «never record» (a tag of the never-record list) gets no entry that comes out of a call, whatever the source
//!   says: [`check_never_record`] runs for `call_note` too, which carries no consent field.
//! * A commitment is born `proposed` when anything but a person at a keyboard (or on their own device) writes it; **only a person**
//!   moves a commitment to `open`, `done` or `dismissed`.

/// Channels of an interaction (the CHECK of `pim.interaction.source`).
pub const SOURCES: [&str; 7] = [
    "manual",
    "call_note",
    "call_transcript",
    "messaging",
    "mail",
    "photo",
    "import",
];
/// What kind of contact it was; the heatmap reads it (`heatmap::kind_of_interaction`).
pub const KINDS: [&str; 7] = [
    "call", "message", "mail", "meeting", "note", "photo", "other",
];
/// The sources that come out of a call (a recording or an after-call note).
pub const CALL_SOURCES: [&str; 2] = ["call_note", "call_transcript"];
/// The default «never record» tags: the same pair the call pipeline excludes (`CALLS_EXCLUDE_TAGS`). The service reads the list
/// from `ERI_PIM_NEVER_RECORD_TAGS` and falls back to this one.
pub const NEVER_RECORD_TAGS: [&str; 2] = ["chiamate-escluse", "privato"];
pub const SUMMARY_MAX: usize = 500;
pub const DESCRIPTION_MAX: usize = 20_000;
/// A pointer, not a payload: a message id, a mail id, an asset id. Anything longer is somebody's text.
pub const REF_MAX: usize = 200;
pub const COMMITMENT_MAX: usize = 500;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Who {
    /// a person at a keyboard or on their own device
    Person,
    /// an agent, a service, an impersonation
    Agent,
}

#[derive(Debug, Clone, Default)]
pub struct NewInteraction {
    pub summary: String,
    pub description: String,
    pub kind: String,
    pub source: String,
    pub external_ref: Option<String>,
    /// `none` | `person_declares`
    pub recording_consent: String,
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum IxError {
    EmptySummary,
    SummaryTooLong,
    DescriptionTooLong,
    BadKind,
    BadSource,
    BadConsent,
    /// a transcript without the person's declaration
    ConsentRequired,
    /// an agent tried to declare consent, or to write a transcript
    ConsentByPersonOnly,
    /// a consent declared on something that is not a recording
    ConsentNotARecording,
    /// the person is flagged «never record»: nothing that comes out of a call is kept about them
    NeverRecord,
    /// `photo` and `messaging` are pointers: without one they are nothing
    RefRequired,
    RefTooLong,
}

impl IxError {
    pub fn code(self) -> &'static str {
        match self {
            IxError::EmptySummary => "pim.summary_required",
            IxError::SummaryTooLong => "pim.summary_too_long",
            IxError::DescriptionTooLong => "pim.description_too_long",
            IxError::BadKind => "pim.bad_interaction_kind",
            IxError::BadSource => "pim.bad_interaction_source",
            IxError::BadConsent => "pim.bad_recording_consent",
            IxError::ConsentRequired => "pim.recording_consent_required",
            IxError::ConsentByPersonOnly => "pim.recording_consent_person_only",
            IxError::ConsentNotARecording => "pim.consent_not_a_recording",
            IxError::NeverRecord => "pim.never_record",
            IxError::RefRequired => "pim.external_ref_required",
            IxError::RefTooLong => "pim.external_ref_too_long",
        }
    }
}

/// May this interaction be written by this caller?
pub fn check_interaction(who: Who, n: &NewInteraction) -> Result<(), IxError> {
    if n.summary.trim().is_empty() {
        return Err(IxError::EmptySummary);
    }
    if n.summary.chars().count() > SUMMARY_MAX {
        return Err(IxError::SummaryTooLong);
    }
    if n.description.chars().count() > DESCRIPTION_MAX {
        return Err(IxError::DescriptionTooLong);
    }
    if !KINDS.contains(&n.kind.as_str()) {
        return Err(IxError::BadKind);
    }
    if !SOURCES.contains(&n.source.as_str()) {
        return Err(IxError::BadSource);
    }
    if n.recording_consent != "none" && n.recording_consent != "person_declares" {
        return Err(IxError::BadConsent);
    }
    let declared = n.recording_consent == "person_declares";
    if n.source == "call_transcript" {
        // nothing is recorded by default: a transcript is a person's, and the person has said they may
        if who != Who::Person {
            return Err(IxError::ConsentByPersonOnly);
        }
        if !declared {
            return Err(IxError::ConsentRequired);
        }
    } else if declared {
        return Err(IxError::ConsentNotARecording);
    }
    if matches!(n.source.as_str(), "photo" | "messaging")
        && n.external_ref
            .as_deref()
            .is_none_or(|r| r.trim().is_empty())
    {
        return Err(IxError::RefRequired);
    }
    if n.external_ref
        .as_deref()
        .is_some_and(|r| r.chars().count() > REF_MAX)
    {
        return Err(IxError::RefTooLong);
    }
    Ok(())
}

/// A call-derived entry (`call_note`, `call_transcript`) about a person who carries one of the `never` tags is refused, whatever the
/// caller declared. Tags compare case-insensitively. Other sources are not touched.
pub fn check_never_record(
    source: &str,
    person_tags: &[String],
    never: &[String],
) -> Result<(), IxError> {
    if !CALL_SOURCES.contains(&source) {
        return Ok(());
    }
    let flagged = person_tags.iter().any(|t| {
        never
            .iter()
            .any(|n| n.trim().eq_ignore_ascii_case(t.trim()))
    });
    if flagged {
        Err(IxError::NeverRecord)
    } else {
        Ok(())
    }
}

// ── commitments ──────────────────────────────────────────────────────────────

pub const STATUSES: [&str; 4] = ["proposed", "open", "done", "dismissed"];
pub const DIRECTIONS: [&str; 2] = ["owed_by_me", "owed_to_me"];
/// Who wrote it (the API's `source`; stored in `proposed_by`, where an older `person` reads as `manual`).
pub const ORIGINS: [&str; 3] = ["manual", "import", "agent"];

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum CmError {
    BadDirection,
    BadStatus,
    BadSource,
    EmptyText,
    TextTooLong,
    /// only a person confirms, closes or dismisses
    PersonRequired,
    /// that move is not one a commitment makes
    BadTransition,
    /// an agent may only touch what is still a proposal
    ProposalsOnly,
}

impl CmError {
    pub fn code(self) -> &'static str {
        match self {
            CmError::BadDirection => "pim.bad_direction",
            CmError::BadStatus => "pim.bad_status",
            CmError::BadSource => "pim.bad_commitment_source",
            CmError::EmptyText => "pim.text_required",
            CmError::TextTooLong => "pim.text_too_long",
            CmError::PersonRequired => "pim.person_required",
            CmError::BadTransition => "pim.bad_transition",
            CmError::ProposalsOnly => "pim.proposals_only",
        }
    }
}

pub fn check_text(t: &str) -> Result<(), CmError> {
    if t.trim().is_empty() {
        Err(CmError::EmptyText)
    } else if t.chars().count() > COMMITMENT_MAX {
        Err(CmError::TextTooLong)
    } else {
        Ok(())
    }
}

pub fn check_direction(d: &str) -> Result<(), CmError> {
    if DIRECTIONS.contains(&d) {
        Ok(())
    } else {
        Err(CmError::BadDirection)
    }
}

/// `(status, origin)` a new commitment is stored with. A person writes `open` (or `proposed` if they say so) and may call the origin
/// `manual` or `import`; anything else is an agent, whatever it claims, and writes `proposed`.
pub fn plan_new(
    who: Who,
    status: Option<&str>,
    origin: Option<&str>,
) -> Result<(&'static str, &'static str), CmError> {
    let o = match origin {
        None => None,
        Some(o) => Some(
            ORIGINS
                .iter()
                .copied()
                .find(|x| *x == o)
                .ok_or(CmError::BadSource)?,
        ),
    };
    let s = match status {
        None => None,
        Some(s) => Some(
            STATUSES
                .iter()
                .copied()
                .find(|x| *x == s)
                .ok_or(CmError::BadStatus)?,
        ),
    };
    match who {
        Who::Agent => {
            if s.is_some_and(|s| s != "proposed") {
                return Err(CmError::PersonRequired);
            }
            Ok(("proposed", "agent"))
        }
        Who::Person => {
            if o == Some("agent") {
                // a person does not write for an agent
                return Err(CmError::BadSource);
            }
            Ok((s.unwrap_or("open"), o.unwrap_or("manual")))
        }
    }
}

/// The status a commitment ends with after a change, or why it may not. `to` is the status asked for, if any; `edits_fields` says
/// that text, due date, direction or the linked interaction change too.
pub fn plan_change(
    who: Who,
    from: &str,
    to: Option<&str>,
    edits_fields: bool,
) -> Result<&'static str, CmError> {
    let from_s = STATUSES
        .iter()
        .copied()
        .find(|x| *x == from)
        .ok_or(CmError::BadStatus)?;
    let to_s = match to {
        None => None,
        Some(t) => Some(
            STATUSES
                .iter()
                .copied()
                .find(|x| *x == t)
                .ok_or(CmError::BadStatus)?,
        ),
    };
    if who == Who::Agent {
        // an agent may refine its own proposal, never decide anything
        if to_s.is_some_and(|t| t != from_s) {
            return Err(CmError::PersonRequired);
        }
        if (edits_fields || to_s.is_some()) && from_s != "proposed" {
            return Err(CmError::ProposalsOnly);
        }
        return Ok(from_s);
    }
    match to_s {
        None => Ok(from_s),
        Some(t) if t == from_s => Ok(from_s),
        // nobody goes back to a proposal
        Some("proposed") => Err(CmError::BadTransition),
        Some(t) => Ok(t),
    }
}

/// May this caller delete a commitment in this status? A person always; an agent only a proposal.
pub fn may_delete(who: Who, status: &str) -> Result<(), CmError> {
    if who == Who::Person || status == "proposed" {
        Ok(())
    } else {
        Err(CmError::ProposalsOnly)
    }
}

/// How an origin reads back (`person`, the default of older rows, is `manual`).
pub fn origin_of(proposed_by: &str) -> &'static str {
    match proposed_by {
        "import" => "import",
        "agent" => "agent",
        _ => "manual",
    }
}
