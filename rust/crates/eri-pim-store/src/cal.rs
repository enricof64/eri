// SPDX-License-Identifier: MPL-2.0
//! Calendars and task lists: what the CalDAV listener and `/v1/calendar` need from the database. The same machinery as the
//! address books (one transaction per write that locks the collection row, `sync_seq`, change log, ETag = hash of the stored
//! bytes), over `pim.calendar` and `pim.cal_object`.

use crate::dav::{Access, Change, Cond, DeleteOutcome};
use crate::{Result, Store};
use eri_pim_core::{etag, ical};

#[derive(Debug, Clone)]
pub struct CalInfo {
    pub id: i64,
    pub owner: String,
    pub slug: String,
    pub display_name: String,
    /// `VEVENT` or `VTODO`
    pub components: Vec<String>,
    pub color: Option<String>,
    pub sort_order: i32,
    /// `native`, `external-mirror` or `import` (an imported feed is read-only: a subscription)
    pub source: String,
    pub sync_seq: i64,
    pub access: Access,
    pub viewer: String,
}

impl CalInfo {
    /// May the viewer write here? A subscription (an imported feed) is read-only for everyone.
    pub fn writable(&self) -> bool {
        self.access.can_write() && self.source != "import"
    }

    pub fn is_tasks(&self) -> bool {
        self.components.iter().any(|c| c == "VTODO")
    }
}

#[derive(Debug, Clone)]
pub struct ObjMeta {
    pub href: String,
    pub uid: String,
    pub etag: String,
    pub component: String,
}

#[derive(Debug, Clone)]
pub struct ObjRow {
    pub href: String,
    pub uid: String,
    pub etag: String,
    pub component: String,
    pub raw: Vec<u8>,
}

#[derive(Debug)]
pub enum ObjPut {
    Created(String),
    Updated(String),
    PreconditionFailed,
    UidConflict(String),
    /// the calendar does not take this component (a task in an event calendar)
    WrongComponent,
}

fn access_of(s: &str) -> Access {
    match s {
        "owner" => Access::Owner,
        "manage" => Access::Manage,
        "write" => Access::Write,
        _ => Access::Read,
    }
}

const CAL_SELECT: &str = "SELECT c.id, c.owner_scope, c.slug, c.display_name, c.components, c.color, c.sort_order, c.source, c.sync_seq,
        CASE WHEN c.owner_scope = $1 THEN 'owner' ELSE a.role END
   FROM pim.calendar c LEFT JOIN pim.calendar_acl a ON a.calendar_id = c.id AND a.user_id = $1
  WHERE (c.owner_scope = $1 OR a.user_id = $1)";

fn cal_of(r: &tokio_postgres::Row, viewer: &str) -> CalInfo {
    CalInfo {
        id: r.get(0),
        owner: r.get(1),
        slug: r.get(2),
        display_name: r.get(3),
        components: r.get(4),
        color: r.get(5),
        sort_order: r.get(6),
        source: r.get(7),
        sync_seq: r.get(8),
        access: access_of(&r.get::<_, String>(9)),
        viewer: viewer.to_string(),
    }
}

fn meta_of(r: &tokio_postgres::Row) -> ObjMeta {
    ObjMeta {
        href: r.get(0),
        uid: r.get(1),
        etag: r.get(2),
        component: r.get(3),
    }
}

const META: &str = "SELECT href, uid, etag, component FROM pim.cal_object";

impl Store {
    /// The calendars and task lists a person reaches: their own first, then the ones shared with them.
    pub async fn calendars_for(&self, person: &str) -> Result<Vec<CalInfo>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("{CAL_SELECT} ORDER BY (c.owner_scope = $1) DESC, c.sort_order, c.id"),
                &[&person],
            )
            .await?;
        Ok(rows.iter().map(|r| cal_of(r, person)).collect())
    }

    pub async fn calendar_at(
        &self,
        person: &str,
        owner: &str,
        slug: &str,
    ) -> Result<Option<CalInfo>> {
        let c = self.conn().await?;
        let q = format!("{CAL_SELECT} AND c.owner_scope = $2 AND c.slug = $3");
        if let Some(r) = c.query(&q, &[&person, &owner, &slug]).await?.first() {
            return Ok(Some(cal_of(r, person)));
        }
        if owner == person
            && let Some((o, s)) = slug.split_once('~')
        {
            return Ok(c
                .query(&q, &[&person, &o, &s])
                .await?
                .first()
                .map(|r| cal_of(r, person)));
        }
        Ok(None)
    }

    /// A new calendar or task list in the person's own home (`MKCALENDAR`).
    pub async fn create_calendar(
        &self,
        owner: &str,
        slug: &str,
        name: &str,
        components: &[String],
        color: Option<&str>,
    ) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.execute(
            "INSERT INTO pim.calendar (owner_scope, slug, display_name, components, color) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (owner_scope, slug) DO NOTHING",
            &[&owner, &slug, &name, &components, &color],
        )
        .await? > 0)
    }

    /// Name, colour and order of a calendar (`PROPPATCH`). Moves the collection's tag so clients notice.
    pub async fn set_calendar_props(
        &self,
        id: i64,
        name: Option<&str>,
        color: Option<&str>,
        order: Option<i32>,
    ) -> Result<()> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        if let Some(n) = name {
            tx.execute(
                "UPDATE pim.calendar SET display_name = $2 WHERE id = $1",
                &[&id, &n],
            )
            .await?;
        }
        if let Some(col) = color {
            tx.execute(
                "UPDATE pim.calendar SET color = $2 WHERE id = $1",
                &[&id, &col],
            )
            .await?;
        }
        if let Some(o) = order {
            tx.execute(
                "UPDATE pim.calendar SET sort_order = $2 WHERE id = $1",
                &[&id, &o],
            )
            .await?;
        }
        tx.execute(
            "UPDATE pim.calendar SET sync_seq = sync_seq + 1 WHERE id = $1",
            &[&id],
        )
        .await?;
        tx.commit().await?;
        Ok(())
    }

    pub async fn cal_seq(&self, id: i64) -> Result<i64> {
        let c = self.conn().await?;
        Ok(
            c.query_one("SELECT sync_seq FROM pim.calendar WHERE id = $1", &[&id])
                .await?
                .get(0),
        )
    }

    pub async fn cal_floor(&self, id: i64) -> Result<i64> {
        let c = self.conn().await?;
        Ok(c
            .query_one(
                "SELECT coalesce((SELECT min(seq) - 1 FROM pim.change_log WHERE collection_kind = 'calendar' AND collection_id = $1), (SELECT sync_seq FROM pim.calendar WHERE id = $1))",
                &[&id],
            )
            .await?
            .get(0))
    }

    pub async fn cal_changes_since(&self, id: i64, since: i64) -> Result<Vec<Change>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT href, op, seq FROM (SELECT DISTINCT ON (href) href, op, seq FROM pim.change_log
                   WHERE collection_kind = 'calendar' AND collection_id = $1 AND seq > $2 ORDER BY href, seq DESC) last ORDER BY seq",
                &[&id, &since],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| Change {
                href: r.get(0),
                deleted: r.get::<_, String>(1) == "delete",
                seq: r.get(2),
            })
            .collect())
    }

    pub async fn object_metas(&self, cal: i64) -> Result<Vec<ObjMeta>> {
        let c = self.conn().await?;
        Ok(c.query(
            &format!("{META} WHERE calendar_id = $1 ORDER BY href"),
            &[&cal],
        )
        .await?
        .iter()
        .map(meta_of)
        .collect())
    }

    pub async fn object_metas_after(
        &self,
        cal: i64,
        after: Option<&str>,
        limit: i64,
    ) -> Result<Vec<ObjMeta>> {
        let c = self.conn().await?;
        let rows = c.query(&format!("{META} WHERE calendar_id = $1 AND ($2::text IS NULL OR href > $2) ORDER BY href LIMIT $3"), &[&cal, &after, &limit]).await?;
        Ok(rows.iter().map(meta_of).collect())
    }

    pub async fn object_metas_by_hrefs(&self, cal: i64, hrefs: &[String]) -> Result<Vec<ObjMeta>> {
        let c = self.conn().await?;
        Ok(c.query(
            &format!("{META} WHERE calendar_id = $1 AND href = ANY($2) ORDER BY href"),
            &[&cal, &hrefs],
        )
        .await?
        .iter()
        .map(meta_of)
        .collect())
    }

    pub async fn objects_raw(&self, cal: i64, hrefs: &[String]) -> Result<Vec<ObjRow>> {
        let c = self.conn().await?;
        let rows = c.query("SELECT href, uid, etag, component, raw FROM pim.cal_object WHERE calendar_id = $1 AND href = ANY($2) ORDER BY href", &[&cal, &hrefs]).await?;
        Ok(rows
            .iter()
            .map(|r| ObjRow {
                href: r.get(0),
                uid: r.get(1),
                etag: r.get(2),
                component: r.get(3),
                raw: r.get(4),
            })
            .collect())
    }

    pub async fn object_row(&self, cal: i64, href: &str) -> Result<Option<ObjRow>> {
        Ok(self
            .objects_raw(cal, &[href.to_string()])
            .await?
            .into_iter()
            .next())
    }

    pub async fn object_by_uid(&self, cal: i64, uid: &str) -> Result<Option<ObjRow>> {
        let c = self.conn().await?;
        let rows = c.query("SELECT href, uid, etag, component, raw FROM pim.cal_object WHERE calendar_id = $1 AND uid = $2", &[&cal, &uid]).await?;
        Ok(rows.first().map(|r| ObjRow {
            href: r.get(0),
            uid: r.get(1),
            etag: r.get(2),
            component: r.get(3),
            raw: r.get(4),
        }))
    }

    /// The objects that MAY overlap `[from, to)` (RFC 3339 instants), by their indexes with a two-day margin for floating
    /// times and zones; the caller expands them and filters exactly. `component` limits to events or tasks.
    pub async fn objects_in_range(
        &self,
        cal: i64,
        from: &str,
        to: &str,
        component: Option<&str>,
    ) -> Result<Vec<ObjRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT href, uid, etag, component, raw FROM pim.cal_object
                  WHERE calendar_id = $1 AND ($4::text IS NULL OR component = $4)
                    AND (dtstart_utc IS NULL OR dtstart_utc < $3::text::timestamptz + interval '2 days')
                    AND (unbounded OR last_occurrence_utc IS NULL OR last_occurrence_utc > $2::text::timestamptz - interval '2 days')
                  ORDER BY href",
                &[&cal, &from, &to, &component],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| ObjRow {
                href: r.get(0),
                uid: r.get(1),
                etag: r.get(2),
                component: r.get(3),
                raw: r.get(4),
            })
            .collect())
    }

    /// Write an object at `href`, honouring `If-Match` / `If-None-Match: *`; bytes stored exactly as sent. Attendees and
    /// organisers are DATA: stored and indexed, never acted upon (nothing in this crate can contact anyone).
    pub async fn put_object(
        &self,
        cal: i64,
        href: &str,
        raw: &[u8],
        cond: &Cond,
        who: &str,
    ) -> Result<ObjPut> {
        let parsed = ical::parse(raw)?;
        let ix = parsed.index()?;
        let new_etag = etag(raw);
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let comps: Vec<String> = tx
            .query_one(
                "SELECT components FROM pim.calendar WHERE id = $1 FOR UPDATE",
                &[&cal],
            )
            .await?
            .get(0);
        if !comps.iter().any(|k| k == ix.kind.as_str()) {
            return Ok(ObjPut::WrongComponent);
        }
        let cur: Option<String> = tx
            .query_opt(
                "SELECT etag FROM pim.cal_object WHERE calendar_id = $1 AND href = $2",
                &[&cal, &href],
            )
            .await?
            .map(|r| r.get(0));
        if cond.if_none_match_star && cur.is_some() {
            return Ok(ObjPut::PreconditionFailed);
        }
        if let Some(m) = &cond.if_match {
            let ok = match (&cur, m.trim()) {
                (Some(_), "*") => true,
                (Some(e), m) => m.trim_start_matches("W/") == e,
                (None, _) => false,
            };
            if !ok {
                return Ok(ObjPut::PreconditionFailed);
            }
        }
        if let Some(r) = tx.query_opt("SELECT href FROM pim.cal_object WHERE calendar_id = $1 AND uid = $2 AND href <> $3", &[&cal, &ix.uid, &href]).await? {
            return Ok(ObjPut::UidConflict(r.get(0)));
        }
        // the same bytes again: no change, no log entry, nobody is told to download it again
        if cur.as_deref() == Some(new_etag.as_str()) {
            return Ok(ObjPut::Updated(new_etag));
        }
        let created = cur.is_none();
        tx.execute(
            "INSERT INTO pim.cal_object (calendar_id, uid, href, raw, etag, component, classification, has_attendees, dtstart_utc, dtend_utc, last_occurrence_utc, unbounded, tzid, all_day, has_rrule)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::text::timestamptz, $10::text::timestamptz, $11::text::timestamptz, $12, $13, $14, $15)
             ON CONFLICT (calendar_id, href) DO UPDATE SET uid = EXCLUDED.uid, raw = EXCLUDED.raw, etag = EXCLUDED.etag, component = EXCLUDED.component,
               classification = EXCLUDED.classification, has_attendees = EXCLUDED.has_attendees, dtstart_utc = EXCLUDED.dtstart_utc, dtend_utc = EXCLUDED.dtend_utc,
               last_occurrence_utc = EXCLUDED.last_occurrence_utc, unbounded = EXCLUDED.unbounded, tzid = EXCLUDED.tzid, all_day = EXCLUDED.all_day,
               has_rrule = EXCLUDED.has_rrule, updated_at = now()",
            &[&cal, &ix.uid, &href, &raw, &new_etag, &ix.kind.as_str(), &ix.classification, &(ix.attendees > 0 || ix.has_organizer),
              &ix.dtstart_utc.map(|d| d.to_rfc3339()), &ix.dtend_utc.map(|d| d.to_rfc3339()), &ix.last_occurrence_utc.map(|d| d.to_rfc3339()),
              &(ix.unbounded || ix.needs_expansion), &ix.tzid, &ix.all_day, &ix.has_rrule],
        )
        .await?;
        let seq: i64 = tx
            .query_one(
                "UPDATE pim.calendar SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq",
                &[&cal],
            )
            .await?
            .get(0);
        tx.execute("INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by, origin, uid) VALUES ('calendar', $1, $2, $3, 'put', $4, $5, $6)", &[&cal, &seq, &href, &who, &crate::sync::origin_of(who), &ix.uid]).await?;
        crate::links::relink(&tx, cal, &ix.uid, &ix.linked_persons).await?;
        tx.commit().await?;
        Ok(if created {
            ObjPut::Created(new_etag)
        } else {
            ObjPut::Updated(new_etag)
        })
    }

    pub async fn delete_object(
        &self,
        cal: i64,
        href: &str,
        if_match: Option<&str>,
        who: &str,
    ) -> Result<DeleteOutcome> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        tx.query_one(
            "SELECT sync_seq FROM pim.calendar WHERE id = $1 FOR UPDATE",
            &[&cal],
        )
        .await?;
        let Some(row) = tx
            .query_opt(
                "SELECT etag, uid FROM pim.cal_object WHERE calendar_id = $1 AND href = $2",
                &[&cal, &href],
            )
            .await?
        else {
            return Ok(DeleteOutcome::NotFound);
        };
        let e: String = row.get(0);
        let gone_uid: String = row.get(1);
        if let Some(m) = if_match
            && m.trim() != "*"
            && m.trim().trim_start_matches("W/") != e
        {
            return Ok(DeleteOutcome::PreconditionFailed);
        }
        tx.execute(
            "DELETE FROM pim.cal_object WHERE calendar_id = $1 AND href = $2",
            &[&cal, &href],
        )
        .await?;
        let seq: i64 = tx
            .query_one(
                "UPDATE pim.calendar SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq",
                &[&cal],
            )
            .await?
            .get(0);
        tx.execute("INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by, origin, uid) VALUES ('calendar', $1, $2, $3, 'delete', $4, $5, $6)", &[&cal, &seq, &href, &who, &crate::sync::origin_of(who), &gone_uid]).await?;
        crate::links::unlink(&tx, cal, &gone_uid).await?;
        tx.commit().await?;
        Ok(DeleteOutcome::Deleted)
    }

    /// Birthdays of the scope's own address books, from the cards: (person id, display name, month, day, year if known).
    /// The ONE source of birthdays; the derived calendar and `/v1/crm/birthdays-today` both read this.
    pub async fn birthday_rows(
        &self,
        scope: &str,
    ) -> Result<Vec<(i64, String, i32, i32, Option<i32>)>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT p.id, c.fn, split_part(c.bday_md, '-', 1)::int, split_part(c.bday_md, '-', 2)::int, extract(year FROM c.bday)::int
                   FROM pim.card c JOIN pim.person p ON p.id = c.person_id
                   JOIN pim.addressbook b ON b.id = c.book_id AND b.owner_scope = p.owner_scope AND b.slug = 'contacts'
                  WHERE p.owner_scope = $1 AND p.deleted_at IS NULL AND c.bday_md IS NOT NULL ORDER BY p.id",
                &[&scope],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| (r.get(0), r.get(1), r.get(2), r.get(3), r.get(4)))
            .collect())
    }
}
