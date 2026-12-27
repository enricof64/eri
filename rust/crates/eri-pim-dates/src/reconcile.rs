// SPDX-License-Identifier: MPL-2.0
//! The one writer of the special-dates calendar. It runs in the service that holds the writer lock, only when the flag is on, and
//! touches only the collection with the reserved slug **and** `source = 'import'` (a read-only subscription: DAV and
//! `/v1/calendar` already refuse writes to it). A pass computes the wanted objects from the cards, the special dates and the
//! tags, compares their ETags with the stored ones and writes the difference, one `sync_seq` step and one change-log row per
//! object, in one transaction: an unchanged calendar costs two reads and no write, and a device sees exactly what changed.

use crate::{
    DISPLAY_NAME, DUE_SLUG, Derived, DueTask, HIDE_TAG, PersonDates, SLUG, Special, card_dates,
    derive, derive_due, parse_day,
};
use deadpool_postgres::Pool;
use eri_pim_core::{etag, ical};
use std::collections::BTreeMap;

const WHO: &str = "special-dates";
const WHO_DUE: &str = "due-dates";

#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Stats {
    pub scopes: usize,
    pub put: usize,
    pub deleted: usize,
    /// open tasks with a due date that repeat and are therefore not listed (the deadline calendar only)
    pub skipped_recurring: usize,
}

fn db<E: std::fmt::Display>(_: E) -> String {
    "special dates: database error".into()
}

/// Bring the calendar of every scope up to date. Safe to run again and again.
pub async fn reconcile(pool: &Pool) -> Result<Stats, String> {
    let mut stats = Stats::default();
    let scopes: Vec<String> = {
        let c = pool.get().await.map_err(db)?;
        c.query(
            "SELECT owner_scope FROM pim.person WHERE deleted_at IS NULL
             UNION SELECT owner_scope FROM pim.calendar WHERE slug = $1 AND source = 'import' ORDER BY 1",
            &[&SLUG],
        )
        .await
        .map_err(db)?
        .iter()
        .map(|r| r.get(0))
        .collect()
    };
    for scope in scopes {
        let (p, d) = one_scope(pool, &scope).await?;
        stats.scopes += 1;
        stats.put += p;
        stats.deleted += d;
    }
    Ok(stats)
}

/// Remove the derived calendars (the flag was turned off). Only collections this crate made are removed.
pub async fn purge(pool: &Pool) -> Result<usize, String> {
    let c = pool.get().await.map_err(db)?;
    let n = c
        .execute(
            "DELETE FROM pim.calendar WHERE slug = $1 AND source = 'import'",
            &[&SLUG],
        )
        .await
        .map_err(db)?;
    Ok(n as usize)
}

async fn inputs(c: &deadpool_postgres::Object, scope: &str) -> Result<Vec<PersonDates>, String> {
    let mut people: BTreeMap<i64, PersonDates> = BTreeMap::new();
    for r in c
        .query(
            "SELECT p.id, p.display_name_idx, EXISTS (SELECT 1 FROM pim.person_tag t WHERE t.person_id = p.id AND t.tag = $2)
               FROM pim.person p WHERE p.owner_scope = $1 AND p.deleted_at IS NULL ORDER BY p.id",
            &[&scope, &HIDE_TAG],
        )
        .await
        .map_err(db)?
    {
        let id: i64 = r.get(0);
        people.insert(
            id,
            PersonDates {
                person_id: id,
                name: r.get(1),
                visible: !r.get::<_, bool>(2),
                birthday: None,
                anniversary: None,
                specials: vec![],
            },
        );
    }
    // the scope's own contacts book, the same rule as the birthday list of the contact routes
    let mut seen = std::collections::BTreeSet::new();
    for r in c
        .query(
            "SELECT p.id, k.fn, k.raw FROM pim.card k JOIN pim.person p ON p.id = k.person_id
               JOIN pim.addressbook b ON b.id = k.book_id AND b.owner_scope = p.owner_scope AND b.slug = 'contacts'
              WHERE p.owner_scope = $1 AND p.deleted_at IS NULL ORDER BY p.id, k.href",
            &[&scope],
        )
        .await
        .map_err(db)?
    {
        let id: i64 = r.get(0);
        if !seen.insert(id) {
            continue; // a person with several cards: the first one decides
        }
        let Some(p) = people.get_mut(&id) else { continue };
        let fn_: String = r.get(1);
        if !fn_.trim().is_empty() {
            p.name = fn_;
        }
        let raw: Vec<u8> = r.get(2);
        (p.birthday, p.anniversary) = card_dates(&raw);
    }
    for r in c
        .query(
            "SELECT s.id, s.person_id, s.label, s.on_date::text, s.yearly FROM pim.special_date s
               JOIN pim.person p ON p.id = s.person_id WHERE p.owner_scope = $1 AND p.deleted_at IS NULL ORDER BY s.id",
            &[&scope],
        )
        .await
        .map_err(db)?
    {
        let pid: i64 = r.get(1);
        let on: String = r.get(3);
        let (Some(p), Some(on)) = (people.get_mut(&pid), parse_day(&on, false)) else { continue };
        p.specials.push(Special { id: r.get(0), label: r.get(2), on, yearly: r.get(4) });
    }
    Ok(people.into_values().collect())
}

async fn one_scope(pool: &Pool, scope: &str) -> Result<(usize, usize), String> {
    let mut c = pool.get().await.map_err(db)?;
    let want = derive(&inputs(&c, scope).await?);
    write_collection(&mut c, scope, SLUG, DISPLAY_NAME, WHO, &want).await
}

/// Bring ONE derived collection of one scope to `want`: create it when there is something to show, write the difference, one
/// `sync_seq` step and one change-log row per object, all in one transaction. A collection with that slug that a person made
/// (`source` is not `import`) is never touched.
async fn write_collection(
    c: &mut deadpool_postgres::Object,
    scope: &str,
    slug: &str,
    display_name: &str,
    who: &str,
    want: &[Derived],
) -> Result<(usize, usize), String> {
    let tx = c.transaction().await.map_err(db)?;
    let row = tx
        .query_opt(
            "SELECT id, source FROM pim.calendar WHERE owner_scope = $1 AND slug = $2 FOR UPDATE",
            &[&scope, &slug],
        )
        .await
        .map_err(db)?;
    let cal: i64 = match row {
        Some(r) => {
            if r.get::<_, String>(1) != "import" {
                return Ok((0, 0)); // a calendar a person made with that name: never touched
            }
            r.get(0)
        }
        None if want.is_empty() => return Ok((0, 0)),
        None => tx
            .query_one(
                "INSERT INTO pim.calendar (owner_scope, slug, display_name, components, source, sort_order)
                 VALUES ($1, $2, $3, '{VEVENT}', 'import', 100) RETURNING id",
                &[&scope, &slug, &display_name],
            )
            .await
            .map_err(db)?
            .get(0),
    };
    let have: BTreeMap<String, String> = tx
        .query(
            "SELECT href, etag FROM pim.cal_object WHERE calendar_id = $1",
            &[&cal],
        )
        .await
        .map_err(db)?
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect();
    let (mut put, mut deleted) = (0, 0);
    for d in want {
        let new_etag = etag(&d.raw);
        if have.get(&d.href) == Some(&new_etag) {
            continue;
        }
        let ix = ical::parse(&d.raw).and_then(|c| c.index()).map_err(db)?;
        tx.execute(
            "INSERT INTO pim.cal_object (calendar_id, uid, href, raw, etag, component, classification, has_attendees, dtstart_utc, dtend_utc, last_occurrence_utc, unbounded, tzid, all_day, has_rrule)
             VALUES ($1, $2, $3, $4, $5, 'VEVENT', $6, false, $7::text::timestamptz, $8::text::timestamptz, $9::text::timestamptz, $10, $11, $12, $13)
             ON CONFLICT (calendar_id, href) DO UPDATE SET uid = EXCLUDED.uid, raw = EXCLUDED.raw, etag = EXCLUDED.etag,
               classification = EXCLUDED.classification, dtstart_utc = EXCLUDED.dtstart_utc, dtend_utc = EXCLUDED.dtend_utc,
               last_occurrence_utc = EXCLUDED.last_occurrence_utc, unbounded = EXCLUDED.unbounded, tzid = EXCLUDED.tzid,
               all_day = EXCLUDED.all_day, has_rrule = EXCLUDED.has_rrule, updated_at = now()",
            &[&cal, &d.uid, &d.href, &d.raw, &new_etag, &ix.classification,
              &ix.dtstart_utc.map(|t| t.to_rfc3339()), &ix.dtend_utc.map(|t| t.to_rfc3339()), &ix.last_occurrence_utc.map(|t| t.to_rfc3339()),
              &(ix.unbounded || ix.needs_expansion), &ix.tzid, &ix.all_day, &ix.has_rrule],
        )
        .await
        .map_err(db)?;
        log(&tx, cal, &d.href, "put", who).await?;
        put += 1;
    }
    for href in have.keys().filter(|h| !want.iter().any(|d| &d.href == *h)) {
        tx.execute(
            "DELETE FROM pim.cal_object WHERE calendar_id = $1 AND href = $2",
            &[&cal, href],
        )
        .await
        .map_err(db)?;
        log(&tx, cal, href, "delete", who).await?;
        deleted += 1;
    }
    tx.commit().await.map_err(db)?;
    Ok((put, deleted))
}

async fn log(
    tx: &deadpool_postgres::Transaction<'_>,
    cal: i64,
    href: &str,
    op: &str,
    who: &str,
) -> Result<(), String> {
    let seq: i64 = tx
        .query_one(
            "UPDATE pim.calendar SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq",
            &[&cal],
        )
        .await
        .map_err(db)?
        .get(0);
    tx.execute(
        "INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by) VALUES ('calendar', $1, $2, $3, $4, $5)",
        &[&cal, &seq, &href, &op, &who],
    )
    .await
    .map_err(db)?;
    Ok(())
}

// ── the task-deadlines calendar (docs/dev/eri-pim-due-calendar.md) ───────────────────────────────────────────────────────────

/// Remove the derived deadline calendars (the flag was turned off). Only collections this crate made are removed.
pub async fn purge_due(pool: &Pool) -> Result<usize, String> {
    let c = pool.get().await.map_err(db)?;
    let n = c
        .execute(
            "DELETE FROM pim.calendar WHERE slug = $1 AND source = 'import'",
            &[&DUE_SLUG],
        )
        .await
        .map_err(db)?;
    Ok(n as usize)
}

/// Bring the deadline calendar of every person up to date. A person's calendar lists the open, dated tasks of the lists they own
/// and of the lists shared with them (the same lists their task app shows); a person who has none has no calendar. `name` is the
/// display name, `tz` the zone that decides which day a UTC due time falls on. Safe to run again and again.
pub async fn reconcile_due(pool: &Pool, name: &str, tz: chrono_tz::Tz) -> Result<Stats, String> {
    let mut stats = Stats::default();
    let scopes: Vec<String> = {
        let c = pool.get().await.map_err(db)?;
        c.query(
            "SELECT owner_scope FROM pim.calendar WHERE 'VTODO' = ANY(components)
             UNION SELECT a.user_id FROM pim.calendar_acl a JOIN pim.calendar c ON c.id = a.calendar_id WHERE 'VTODO' = ANY(c.components)
             UNION SELECT owner_scope FROM pim.calendar WHERE slug = $1 AND source = 'import' ORDER BY 1",
            &[&DUE_SLUG],
        )
        .await
        .map_err(db)?
        .iter()
        .map(|r| r.get(0))
        .collect()
    };
    for scope in scopes {
        let mut c = pool.get().await.map_err(db)?;
        let tasks: Vec<DueTask> = c
            .query(
                "SELECT c.id::text, o.raw FROM pim.cal_object o JOIN pim.calendar c ON c.id = o.calendar_id
                  WHERE o.component = 'VTODO' AND 'VTODO' = ANY(c.components)
                    AND (c.owner_scope = $1 OR EXISTS (SELECT 1 FROM pim.calendar_acl a WHERE a.calendar_id = c.id AND a.user_id = $1))
                  ORDER BY c.id, o.href",
                &[&scope],
            )
            .await
            .map_err(db)?
            .iter()
            .map(|r| DueTask { list: r.get(0), raw: r.get(1) })
            .collect();
        let out = derive_due(&tasks, tz);
        let (p, d) = write_collection(&mut c, &scope, DUE_SLUG, name, WHO_DUE, &out.events).await?;
        stats.scopes += 1;
        stats.put += p;
        stats.deleted += d;
        stats.skipped_recurring += out.skipped_recurring;
    }
    Ok(stats)
}
