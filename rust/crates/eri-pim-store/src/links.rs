// SPDX-License-Identifier: MPL-2.0
//! Events linked to a person without an invitation, and the per-day aggregate of what happened with a person (migration 0036).
//!
//! `pim.event_person_link` and `pim.interaction_day` are DERIVED: the bytes of the events and the interaction rows are the truth, the
//! mirror files carry them, and `rebuild` / [`Store::reindex_event_links`] / [`Store::refresh_interaction_days`] make the tables again.
//! Nothing here can cause a message: this crate does not depend on the scheduling crate.

use crate::{Result, Store};
use eri_pim_core::ical;
use tokio_postgres::Transaction;

async fn present(tx: &Transaction<'_>) -> Result<bool> {
    Ok(tx
        .query_one(
            "SELECT to_regclass('pim.event_person_link') IS NOT NULL",
            &[],
        )
        .await?
        .get(0))
}

/// Replace the links of one event with `linked` (card uids of the calendar owner's address books). A uid that matches no card of that
/// owner links nobody; the property stays in the bytes, so a card added later is found by a re-index.
pub(crate) async fn relink(
    tx: &Transaction<'_>,
    cal: i64,
    uid: &str,
    linked: &[String],
) -> Result<()> {
    if !present(tx).await? {
        return Ok(());
    }
    tx.execute(
        "DELETE FROM pim.event_person_link WHERE calendar_id = $1 AND uid = $2",
        &[&cal, &uid],
    )
    .await?;
    for l in linked {
        tx.execute(
            "INSERT INTO pim.event_person_link (calendar_id, uid, person_id)
             SELECT $1, $2, c.person_id FROM pim.card c JOIN pim.addressbook b ON b.id = c.book_id
              WHERE (c.uid = $3 OR position('X-ERI-MERGED-UID:' || $3 || E'\r\n' in convert_from(c.raw, 'UTF8')) > 0)
                AND c.person_id IS NOT NULL AND b.owner_scope = (SELECT owner_scope FROM pim.calendar WHERE id = $1)
             ON CONFLICT DO NOTHING",
            &[&cal, &uid, l],
        )
        .await?;
    }
    Ok(())
}

pub(crate) async fn unlink(tx: &Transaction<'_>, cal: i64, uid: &str) -> Result<()> {
    if present(tx).await? {
        tx.execute(
            "DELETE FROM pim.event_person_link WHERE calendar_id = $1 AND uid = $2",
            &[&cal, &uid],
        )
        .await?;
    }
    Ok(())
}

pub(crate) async fn reindex_all(tx: &Transaction<'_>) -> Result<usize> {
    if !present(tx).await? {
        return Ok(0);
    }
    tx.execute("DELETE FROM pim.event_person_link", &[]).await?;
    let rows = tx.query("SELECT calendar_id, uid, raw FROM pim.cal_object WHERE component = 'VEVENT' AND position('X-ERI-LINKED-PERSON' in convert_from(raw, 'UTF8')) > 0", &[]).await?;
    let mut n = 0;
    for r in rows {
        let (cal, uid, raw): (i64, String, Vec<u8>) = (r.get(0), r.get(1), r.get(2));
        if let Ok(c) = ical::parse(&raw)
            && let Ok(ix) = c.index()
        {
            relink(tx, cal, &uid, &ix.linked_persons).await?;
            n += 1;
        }
    }
    Ok(n)
}

#[derive(Debug, Clone)]
pub struct LinkedEvent {
    pub calendar_id: i64,
    pub uid: String,
    pub href: String,
    pub dtstart_utc: Option<String>,
    pub dtend_utc: Option<String>,
}

impl Store {
    /// The uid of the card to put in `X-ERI-LINKED-PERSON` for a person of `owner_scope` (their own card, the default book first).
    pub async fn card_uid_of_person(
        &self,
        owner_scope: &str,
        person: i64,
    ) -> Result<Option<String>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT c.uid FROM pim.card c JOIN pim.person p ON p.id = c.person_id JOIN pim.addressbook b ON b.id = c.book_id
              WHERE p.id = $1 AND p.owner_scope = $2 AND p.deleted_at IS NULL AND b.owner_scope = $2
              ORDER BY (b.slug = 'contacts') DESC, c.id LIMIT 1",
            &[&person, &owner_scope],
        )
        .await?
        .map(|r| r.get(0)))
    }

    /// Who the card uids of an event name: `(uid as written, person id, card name)`, through the same resolution as the index (a card
    /// that was merged into another still answers, with the survivor). A uid that matches nobody is left out.
    pub async fn people_of_cards(
        &self,
        owner_scope: &str,
        uids: &[String],
    ) -> Result<Vec<(String, i64, String)>> {
        let c = self.conn().await?;
        let mut out = Vec::new();
        for u in uids {
            if let Some(r) = c
                .query_opt(
                    "SELECT c.person_id, c.fn FROM pim.card c JOIN pim.addressbook b ON b.id = c.book_id JOIN pim.person p ON p.id = c.person_id
                      WHERE (c.uid = $2 OR position('X-ERI-MERGED-UID:' || $2 || E'\r\n' in convert_from(c.raw, 'UTF8')) > 0)
                        AND p.deleted_at IS NULL AND b.owner_scope = $1 ORDER BY (c.uid = $2) DESC, c.id LIMIT 1",
                    &[&owner_scope, u],
                )
                .await?
            {
                out.push((u.clone(), r.get(0), r.get(1)));
            }
        }
        Ok(out)
    }

    /// Make `pim.event_person_link` again from the events (a repair, and the last step of a restore).
    pub async fn reindex_event_links(&self) -> Result<usize> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let n = reindex_all(&tx).await?;
        tx.commit().await?;
        Ok(n)
    }

    /// The events linked to a person that start in `[from, to)` (RFC 3339 instants): the micro calendar at the bottom of a card.
    pub async fn events_linked_to(
        &self,
        person_id: i64,
        from: &str,
        to: &str,
    ) -> Result<Vec<LinkedEvent>> {
        let c = self.conn().await?;
        Ok(c.query(
            "SELECT o.calendar_id, o.uid, o.href, o.dtstart_utc::text, o.dtend_utc::text
               FROM pim.event_person_link l JOIN pim.cal_object o ON o.calendar_id = l.calendar_id AND o.uid = l.uid
              WHERE l.person_id = $1 AND o.dtstart_utc >= $2::text::timestamptz AND o.dtstart_utc < $3::text::timestamptz ORDER BY o.dtstart_utc",
            &[&person_id, &from, &to],
        )
        .await?
        .iter()
        .map(|r| LinkedEvent { calendar_id: r.get(0), uid: r.get(1), href: r.get(2), dtstart_utc: r.get(3), dtend_utc: r.get(4) })
        .collect())
    }

    /// Make a person's days again from their interactions and the events linked to them (one event, one day: its start; a series counts
    /// its first occurrence: expanding is the caller's choice). Photo days are the photo service's to give: see `add_photo_days`.
    pub async fn refresh_interaction_days(&self, person_id: i64) -> Result<()> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        tx.execute(
            "DELETE FROM pim.interaction_day WHERE person_id = $1 AND kind <> 'photo'",
            &[&person_id],
        )
        .await?;
        for r in tx
            .query("SELECT coalesce(occurred_at::date, happened_at)::text, source, kind FROM pim.interaction WHERE person_id = $1", &[&person_id])
            .await?
        {
            let day: String = r.get(0);
            let kind = eri_pim_core::heatmap::kind_of_interaction(&r.get::<_, String>(1), &r.get::<_, String>(2));
            if kind == "photo" {
                continue;
            }
            tx.execute(
                "INSERT INTO pim.interaction_day (person_id, day, kind, n) VALUES ($1, $2::text::date, $3, 1) ON CONFLICT (person_id, day, kind) DO UPDATE SET n = pim.interaction_day.n + 1",
                &[&person_id, &day, &kind],
            )
            .await?;
        }
        tx.execute(
            "INSERT INTO pim.interaction_day (person_id, day, kind, n)
             SELECT $1, (o.dtstart_utc AT TIME ZONE 'UTC')::date, 'event', count(*)
               FROM pim.event_person_link l JOIN pim.cal_object o ON o.calendar_id = l.calendar_id AND o.uid = l.uid
              WHERE l.person_id = $1 AND o.dtstart_utc IS NOT NULL GROUP BY 2
             ON CONFLICT (person_id, day, kind) DO UPDATE SET n = excluded.n",
            &[&person_id],
        )
        .await?;
        tx.commit().await?;
        Ok(())
    }

    /// The photo service's days for a person (a count per day, from the service; nothing of the photos is stored): replaces the
    /// `photo` rows.
    pub async fn set_photo_days(&self, person_id: i64, days: &[(String, i32)]) -> Result<()> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        tx.execute(
            "DELETE FROM pim.interaction_day WHERE person_id = $1 AND kind = 'photo'",
            &[&person_id],
        )
        .await?;
        for (d, n) in days.iter().filter(|(_, n)| *n > 0) {
            tx.execute("INSERT INTO pim.interaction_day (person_id, day, kind, n) VALUES ($1, $2::text::date, 'photo', $3)", &[&person_id, d, n]).await?;
        }
        tx.commit().await?;
        Ok(())
    }

    /// The rows of a person's heatmap, for a year or for all of it.
    pub async fn interaction_days(
        &self,
        person_id: i64,
    ) -> Result<Vec<eri_pim_core::heatmap::DayRow>> {
        let c = self.conn().await?;
        Ok(c.query(
            "SELECT day::text, kind, n FROM pim.interaction_day WHERE person_id = $1 ORDER BY day",
            &[&person_id],
        )
        .await?
        .iter()
        .filter_map(|r| {
            eri_pim_core::heatmap::DayRow::from_text(
                &r.get::<_, String>(0),
                r.get(1),
                r.get::<_, i32>(2) as u32,
            )
        })
        .collect())
    }
}
