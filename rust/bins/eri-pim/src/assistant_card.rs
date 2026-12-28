// SPDX-License-Identifier: MPL-2.0
//! `POST /v1/pim/people/assistant-card`: the assistant as a REAL contact in the person's address book
//! (docs/brain-assist/spec/1005).
//!
//! One call says what the assistant's card should be (`name`, `phone`, `photo_b64`, `voip`) and whether the person wants it
//! (`enabled`); the service finds the card, creates or adopts it, and writes ONLY what it owns.
//!
//! * **Finding.** First the marker line `X-ERI-ASSISTANT:1`; else a card that carries the assistant's number (E.164 key) is
//!   ADOPTED (the contact the person made by hand); never by name alone, so a real person called like the assistant is never
//!   touched. The person's own `self` card is never adopted. No match: a new card.
//! * **What it owns.** `FN`/`N` (the assistant's name, renamed when the assistant is), `PHOTO` (only while it still holds the
//!   picture ERI wrote: a photo the person chose is kept), and the marker lines. Everything else is the person's: the number
//!   and the call endpoint are ADDED when missing and never rewritten, nothing is ever removed.
//! * **Starred.** `X-ERI-FAVORITE:1` says "show me among the favourites"; vCard has no standard starred field, so the phone app
//!   stars the contact locally from this marker.
//! * **Quiet.** No change in the bytes = no write (every write makes every phone sync again).
//! * **Off.** `enabled: false` removes only the marker lines of a flagged card; the contact stays the person's.

use crate::crm::{body_json, db, open, s};
use crate::{App, Verified, detail, ok};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, Extension, State};
use axum::response::Response;
use axum::routing::post;
use eri_pim_core::content::{Line, escape_text, unescape_text};
use eri_pim_core::phone::normalize_e164;
use eri_pim_core::vcard::{self, VCard, Version};
use eri_pim_store::StoreError;
use serde_json::json;

pub const MARKER: &str = "X-ERI-ASSISTANT";
pub const FAVORITE: &str = "X-ERI-FAVORITE";
pub const PHOTO_SUM: &str = "X-ERI-PHOTO-SUM";
/// The largest picture accepted (base64 characters): a 256 px PNG is about 60 KB.
pub const MAX_PHOTO_B64: usize = 131_072;
const MAX_NAME: usize = 48;

pub fn routes() -> Router<App> {
    Router::new()
        .route("/v1/pim/people/assistant-card", post(upsert))
        .layer(DefaultBodyLimit::max(MAX_PHOTO_B64 + 8192))
}

/// What the card should say. `phone` is E.164 (`+…`), `voip` a URI the phone app recognises (`sip:…`).
#[derive(Debug, Clone, Default)]
pub struct Spec {
    pub name: String,
    pub phone: Option<String>,
    pub photo_b64: Option<String>,
    pub voip: Option<String>,
}

#[derive(Debug, Default, PartialEq, Eq)]
pub struct Outcome {
    pub changed: bool,
    /// fields the person's edits were kept for
    pub kept: Vec<&'static str>,
}

fn sum_of(value: &str) -> String {
    eri_pim_core::etag(value.as_bytes()).trim_matches('"')[..16].to_string()
}

fn photo_value(version: &Version, mime: &str, b64: &str) -> (Vec<(String, Vec<String>)>, String) {
    if matches!(version, Version::V3) {
        let t = if mime.ends_with("png") { "PNG" } else { "JPEG" };
        (
            vec![
                ("ENCODING".into(), vec!["b".into()]),
                ("TYPE".into(), vec![t.into()]),
            ],
            b64.to_string(),
        )
    } else {
        (vec![], format!("data:{mime};base64,{b64}"))
    }
}

/// `image/png` / `image/jpeg` from the base64 text itself, or `None` (not a picture this service writes).
pub fn mime_of(b64: &str) -> Option<&'static str> {
    if b64.is_empty() || b64.len() > MAX_PHOTO_B64 {
        return None;
    }
    if !b64
        .bytes()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'+' | b'/' | b'='))
    {
        return None;
    }
    if b64.starts_with("iVBORw0KGgo") {
        Some("image/png")
    } else if b64.starts_with("/9j/") {
        Some("image/jpeg")
    } else {
        None
    }
}

pub fn is_flagged(card: &VCard) -> bool {
    card.lines.iter().any(|l| l.name == MARKER)
}

/// Does a `TEL` of the card equal `phone` (by E.164 key)?
pub fn has_number(card: &VCard, phone: &str) -> bool {
    let want = normalize_e164(phone, "");
    want.is_some()
        && card
            .lines
            .iter()
            .any(|l| l.name == "TEL" && normalize_e164(&unescape_text(&l.value), "") == want)
}

fn set_name(card: &mut VCard, name: &str) -> bool {
    let want_fn = escape_text(name);
    let want_n = format!(";{};;;", escape_text(name));
    let cur_fn = card
        .lines
        .iter()
        .find(|l| l.name == "FN")
        .map(|l| l.value.clone());
    let cur_n = card
        .lines
        .iter()
        .find(|l| l.name == "N")
        .map(|l| l.value.clone());
    if cur_fn.as_deref() == Some(want_fn.as_str()) && cur_n.as_deref() == Some(want_n.as_str()) {
        return false;
    }
    card.lines.retain(|l| l.name != "N" && l.name != "FN");
    card.lines.insert(0, Line::new("FN", &want_fn));
    card.lines.insert(0, Line::new("N", &want_n));
    true
}

fn ensure(card: &mut VCard, name: &str, value: &str) -> bool {
    if card
        .lines
        .iter()
        .any(|l| l.name == name && l.value == value)
    {
        return false;
    }
    card.lines.retain(|l| l.name != name);
    card.lines.push(Line::new(name, value));
    true
}

/// Make `card` say what `spec` says, touching only what ERI owns. Pure: no I/O, no clock.
pub fn apply(card: &mut VCard, spec: &Spec) -> Outcome {
    let mut out = Outcome::default();
    out.changed |= set_name(card, &spec.name);
    out.changed |= ensure(card, MARKER, "1");
    out.changed |= ensure(card, FAVORITE, "1");
    if let Some(phone) = spec.phone.as_deref().filter(|p| !p.is_empty())
        && !has_number(card, phone)
    {
        let mut l = Line::new("TEL", &escape_text(phone));
        l.params.push(("TYPE".into(), vec!["cell".into()]));
        card.lines.push(l);
        out.changed = true;
    }
    if let Some(v) = spec.voip.as_deref().filter(|v| !v.is_empty())
        && !card
            .lines
            .iter()
            .any(|l| l.name == "IMPP" && unescape_text(&l.value) == v)
    {
        let mut l = Line::new("IMPP", &escape_text(v));
        l.params.push(("X-ERI-KIND".into(), vec!["call".into()]));
        card.lines.push(l);
        out.changed = true;
    }
    if let Some(b64) = spec.photo_b64.as_deref()
        && let Some(mime) = mime_of(b64)
    {
        let (params, value) = photo_value(&card.version, mime, b64);
        let mine = sum_of(&value);
        let current = card
            .lines
            .iter()
            .find(|l| l.name == "PHOTO")
            .map(|l| l.value.clone());
        let recorded = card
            .lines
            .iter()
            .find(|l| l.name == PHOTO_SUM)
            .map(|l| l.value.clone());
        match current {
            None => {
                card.lines.retain(|l| l.name != PHOTO_SUM);
                let mut l = Line::new("PHOTO", &value);
                l.params = params;
                card.lines.push(l);
                card.lines.push(Line::new(PHOTO_SUM, &mine));
                out.changed = true;
            }
            Some(cur) if sum_of(&cur) == mine => {
                // already the picture; make sure the record of ownership is there
                out.changed |= ensure(card, PHOTO_SUM, &mine);
            }
            Some(cur) if recorded.as_deref() == Some(sum_of(&cur).as_str()) => {
                // still the picture ERI wrote earlier (an older one): it is ours to renew
                card.lines
                    .retain(|l| l.name != "PHOTO" && l.name != PHOTO_SUM);
                let mut l = Line::new("PHOTO", &value);
                l.params = params;
                card.lines.push(l);
                card.lines.push(Line::new(PHOTO_SUM, &mine));
                out.changed = true;
            }
            Some(_) => out.kept.push("photo"),
        }
    }
    out
}

/// Take the marker lines off (the person turned the feature off): the contact stays, with everything in it.
pub fn unflag(card: &mut VCard) -> bool {
    let before = card.lines.len();
    card.lines
        .retain(|l| l.name != MARKER && l.name != FAVORITE && l.name != PHOTO_SUM);
    card.lines.len() != before
}

fn spec_of(m: &serde_json::Map<String, serde_json::Value>) -> Result<(bool, Spec), Response> {
    let enabled = m
        .get("enabled")
        .and_then(|v| v.as_bool())
        .ok_or_else(|| detail(422, "enabled is required"))?;
    let name = s(m, "name").unwrap_or_default().trim().to_string();
    if enabled
        && (name.is_empty()
            || name.chars().count() > MAX_NAME
            || name.chars().any(|c| c.is_control()))
    {
        return Err(detail(422, "assistant_card.name"));
    }
    let phone = s(m, "phone").filter(|p| !p.trim().is_empty());
    if let Some(p) = &phone
        && (!p.starts_with('+') || normalize_e164(p, "").is_none())
    {
        return Err(detail(422, "assistant_card.phone"));
    }
    let photo = s(m, "photo_b64").filter(|p| !p.is_empty());
    if let Some(p) = &photo
        && mime_of(p).is_none()
    {
        return Err(detail(422, "assistant_card.photo"));
    }
    let voip = s(m, "voip").filter(|v| !v.is_empty());
    if let Some(v) = &voip
        && (v.len() > 128
            || !v.starts_with("sip:")
            || v.chars().any(|c| c.is_control() || c.is_whitespace()))
    {
        return Err(detail(422, "assistant_card.voip"));
    }
    Ok((
        enabled,
        Spec {
            name,
            phone,
            photo_b64: photo,
            voip,
        },
    ))
}

async fn upsert(State(app): State<App>, h: Extension<Verified>, body: Bytes) -> Response {
    let m = match body_json(&body) {
        Ok(m) => m,
        Err(r) => return r,
    };
    let (_, scope) = match open(&app, &h, &s(&m, "user_id").unwrap_or_default()).await {
        Ok(v) => v,
        Err(r) => return r,
    };
    let (enabled, spec) = match spec_of(&m) {
        Ok(v) => v,
        Err(r) => return r,
    };
    for attempt in 0..2 {
        match run(&app, &scope, enabled, &spec).await {
            Ok(v) => return v,
            Err(StoreError::Conflict) if attempt == 0 => continue,
            Err(StoreError::Conflict) => return detail(409, "crm.conflict"),
            Err(e) => return db(e),
        }
    }
    detail(409, "crm.conflict")
}

async fn run(app: &App, scope: &str, enabled: bool, spec: &Spec) -> Result<Response, StoreError> {
    let people = app.store.people(scope).await?;
    let parsed: Vec<_> = people
        .iter()
        .filter_map(|p| {
            p.card_raw
                .as_deref()
                .and_then(|r| vcard::parse(r).ok())
                .map(|c| (p, c))
        })
        .collect();
    let by_marker = parsed.iter().find(|(_, c)| is_flagged(c));
    let by_phone = || {
        let phone = spec.phone.as_deref()?;
        parsed
            .iter()
            .find(|(p, c)| p.kind != "self" && has_number(c, phone))
    };
    let found = by_marker.or_else(|| by_phone().filter(|_| enabled));
    let matched_by = if by_marker.is_some() {
        "marker"
    } else {
        "phone"
    };
    let Some((person, card)) = found else {
        if !enabled {
            return Ok(ok(json!({"action": "absent"})));
        }
        let mut card = VCard {
            version: Version::V4,
            lines: vec![Line::new(
                "UID",
                &format!("urn:uuid:{}", uuid::Uuid::now_v7()),
            )],
        };
        apply(&mut card, spec);
        let uid = card.index("").uid.unwrap_or_default();
        let id = app
            .store
            .create_person(scope, "", &uid, card.to_string_canonical().as_bytes())
            .await?;
        app.mirror.touch();
        return Ok(ok(
            json!({"action": "created", "contact_id": id, "kept": []}),
        ));
    };
    let mut card = card.clone();
    let (action, kept) = if enabled {
        let o = apply(&mut card, spec);
        let a = if !o.changed {
            "unchanged"
        } else if matched_by == "phone" {
            "adopted"
        } else {
            "updated"
        };
        (a, o.kept)
    } else {
        (
            if unflag(&mut card) {
                "unflagged"
            } else {
                "unchanged"
            },
            vec![],
        )
    };
    if action != "unchanged" {
        let uid = card.index("").uid.unwrap_or_default();
        app.store
            .update_person(
                scope,
                person.id,
                None,
                Some((uid.as_str(), card.to_string_canonical().as_bytes())),
                person.card_etag.as_deref(),
            )
            .await?;
        app.mirror.touch();
    }
    Ok(ok(
        json!({"action": action, "contact_id": person.id, "matched_by": matched_by, "kept": kept}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    const PNG: &str = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
    const PNG2: &str = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

    fn spec() -> Spec {
        Spec {
            name: "Vesper".into(),
            phone: Some("+15550100".into()),
            photo_b64: Some(PNG.into()),
            voip: Some("sip:assistant@eri.invalid".into()),
        }
    }

    fn card(text: &str) -> VCard {
        vcard::parse(text.replace('\n', "\r\n").as_bytes()).unwrap()
    }

    /// the card as text with the 75-octet folds undone (a long value is split over lines)
    fn flat(c: &VCard) -> String {
        c.to_string_canonical().replace("\r\n ", "")
    }

    fn v4(extra: &str) -> VCard {
        card(&format!(
            "BEGIN:VCARD\nVERSION:4.0\nUID:urn:uuid:1\nFN:ERI\nN:;ERI;;;\n{extra}END:VCARD\n"
        ))
    }

    #[test]
    fn a_hand_made_contact_is_adopted_and_gets_what_it_lacked() {
        let mut c = v4("TEL;TYPE=cell:+1 555 0100\nNOTE:my own note\nORG:Home\n");
        assert!(has_number(&c, "+15550100"));
        let o = apply(&mut c, &spec());
        let text = c.to_string_canonical();
        assert!(o.changed && o.kept.is_empty());
        assert!(
            text.contains("FN:Vesper")
                && text.contains("NOTE:my own note")
                && text.contains("ORG:Home")
        );
        assert!(text.contains("X-ERI-ASSISTANT:1") && text.contains("X-ERI-FAVORITE:1"));
        assert_eq!(
            text.matches("TEL").count(),
            1,
            "the number it already had is not added twice"
        );
        assert!(
            text.contains("IMPP;X-ERI-KIND=call:sip:assistant@eri.invalid")
                && text.contains("PHOTO:data:image/png;base64,")
        );
    }

    #[test]
    fn a_second_run_changes_nothing() {
        let mut c = v4("");
        apply(&mut c, &spec());
        let once = c.to_string_canonical();
        let mut again = vcard::parse(once.as_bytes()).unwrap();
        assert_eq!(apply(&mut again, &spec()), Outcome::default());
        assert_eq!(again.to_string_canonical(), once);
    }

    #[test]
    fn a_rename_renames_the_card_and_nothing_else() {
        let mut c = v4("NOTE:keep\n");
        apply(&mut c, &spec());
        let mut renamed = spec();
        renamed.name = "Nox".into();
        let o = apply(&mut c, &renamed);
        let text = c.to_string_canonical();
        assert!(
            o.changed
                && text.contains("FN:Nox")
                && !text.contains("Vesper")
                && text.contains("NOTE:keep")
        );
    }

    #[test]
    fn a_photo_the_person_chose_is_kept_and_one_eri_wrote_is_renewed() {
        let mut theirs = v4("PHOTO:data:image/jpeg;base64,/9j/AAAA\n");
        let o = apply(&mut theirs, &spec());
        assert_eq!(o.kept, vec!["photo"]);
        assert!(theirs.to_string_canonical().contains("/9j/AAAA"));
        let mut mine = v4("");
        apply(&mut mine, &spec());
        let mut newer = spec();
        newer.photo_b64 = Some(PNG2.into());
        let o = apply(&mut mine, &newer);
        let text = flat(&mine);
        assert!(o.changed && o.kept.is_empty() && text.contains(PNG2) && !text.contains(PNG));
    }

    #[test]
    fn a_three_point_zero_card_gets_a_three_point_zero_photo() {
        let mut c = card("BEGIN:VCARD\nVERSION:3.0\nFN:ERI\nN:;ERI;;;\nEND:VCARD\n");
        apply(&mut c, &spec());
        assert!(
            c.to_string_canonical()
                .contains("PHOTO;ENCODING=b;TYPE=PNG:")
        );
    }

    #[test]
    fn unflagging_leaves_the_contact() {
        let mut c = v4("TEL:+15550100\n");
        apply(&mut c, &spec());
        assert!(unflag(&mut c));
        let text = c.to_string_canonical();
        assert!(
            !text.contains("X-ERI-ASSISTANT")
                && !text.contains("X-ERI-FAVORITE")
                && !text.contains("X-ERI-PHOTO-SUM")
        );
        assert!(text.contains("FN:Vesper") && text.contains("TEL"));
        assert!(!unflag(&mut c));
    }

    #[test]
    fn matching_is_by_number_never_by_name() {
        let other = v4("TEL:+15550199\n");
        assert!(!has_number(&other, "+15550100") && !is_flagged(&other));
        assert!(!has_number(&other, "not a number"));
    }

    #[test]
    fn pictures_are_checked_by_shape() {
        assert_eq!(mime_of(PNG), Some("image/png"));
        assert_eq!(mime_of("/9j/4AAQ"), Some("image/jpeg"));
        for bad in [
            "",
            "R0lGODlh",
            "iVBORw0KGgo<script>",
            &"A".repeat(MAX_PHOTO_B64 + 1),
        ] {
            assert_eq!(mime_of(bad), None);
        }
    }
}
