// SPDX-License-Identifier: MPL-2.0
//! Operations: the tombstone floor and pruning job, a health probe that touches the database, and the counts a metrics endpoint
//! prints. Counts and durations only: nothing here reads a title, an address or a note.

use crate::{Result, Store};

/// What one pruning pass did.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PruneReport {
    /// rows removed from `pim.change_log`
    pub removed: u64,
    /// collections whose floor moved
    pub collections: u64,
}

/// Numbers for `/metrics`.
#[derive(Debug, Clone, Default)]
pub struct Counts {
    pub addressbooks: i64,
    pub calendars: i64,
    pub people: i64,
    pub change_log_rows: i64,
    pub tombstones: i64,
    /// age in seconds of the oldest change-log row (0 when empty)
    pub oldest_change_secs: f64,
    /// `(status, count)` of the scheduling ledger
    pub ledger: Vec<(String, i64)>,
}

impl Store {
    /// A round trip to the database: `Ok(milliseconds)`.
    pub async fn ping(&self) -> Result<u64> {
        let t = std::time::Instant::now();
        let c = self.conn().await?;
        c.query_one("SELECT 1", &[]).await?;
        Ok(t.elapsed().as_millis() as u64)
    }

    /// Remove change-log rows older than `retain_days`, from the START of each collection's log only (the floor is
    /// `min(seq) - 1`, so what stays must be one unbroken tail). A row is never removed while
    /// * the plain-file mirror has not written it (`respect_export`: the writer reads `seq > exported_seq`), or
    /// * a two-way sync link of the calendar has not handled it (`local_seq` of its state; a link with no state yet protects everything;
    ///   a link that is switched off keeps protecting, because the runner does not notice a pruned journal: delete a link you no longer use).
    ///
    /// A device whose token is below the new floor gets `403 valid-sync-token` and starts over, which is what the floor is for.
    pub async fn prune_change_log(
        &self,
        retain_days: i64,
        respect_export: bool,
    ) -> Result<PruneReport> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let mut rep = PruneReport::default();
        for kind in ["addressbook", "calendar"] {
            // the highest seq per collection that is old enough AND handled by every reader of the log
            let rows = tx
                .query(
                    "SELECT l.collection_id, max(l.seq)
                       FROM pim.change_log l
                      WHERE l.collection_kind = $1
                        AND l.at < now() - make_interval(days => $2::int)
                        AND (NOT $3::boolean OR l.seq <= coalesce((SELECT e.exported_seq FROM pim.export_state e
                                 WHERE e.collection_kind = $1 AND e.collection_key = l.collection_id::text), 0))
                        AND ($1 <> 'calendar' OR l.seq <= coalesce((SELECT min(coalesce((s.state->>'local_seq')::bigint, 0))
                                 FROM pim.sync_link k LEFT JOIN pim.sync_state s ON s.link_id = k.id
                                WHERE k.calendar_id = l.collection_id), l.seq))
                      GROUP BY l.collection_id",
                    &[&kind, &(retain_days.clamp(1, 36500) as i32), &respect_export],
                )
                .await?;
            for r in rows {
                let (id, upto): (i64, i64) = (r.get(0), r.get(1));
                let n = tx
                    .execute(
                        "DELETE FROM pim.change_log WHERE collection_kind = $1 AND collection_id = $2 AND seq <= $3",
                        &[&kind, &id, &upto],
                    )
                    .await?;
                if n > 0 {
                    rep.removed += n;
                    rep.collections += 1;
                }
            }
        }
        tx.commit().await?;
        Ok(rep)
    }

    /// Row counts for the metrics endpoint.
    pub async fn ops_counts(&self) -> Result<Counts> {
        let c = self.conn().await?;
        let r = c
            .query_one(
                "SELECT (SELECT count(*) FROM pim.addressbook), (SELECT count(*) FROM pim.calendar), (SELECT count(*) FROM pim.person),
                        (SELECT count(*) FROM pim.change_log), (SELECT count(*) FROM pim.change_log WHERE op = 'delete'),
                        coalesce((SELECT extract(epoch FROM now() - min(at))::float8 FROM pim.change_log), 0)",
                &[],
            )
            .await?;
        let ledger = c
            .query(
                "SELECT status, count(*) FROM pim.sched_ledger GROUP BY status ORDER BY status",
                &[],
            )
            .await?
            .iter()
            .map(|r| (r.get(0), r.get(1)))
            .collect();
        Ok(Counts {
            addressbooks: r.get(0),
            calendars: r.get(1),
            people: r.get(2),
            change_log_rows: r.get(3),
            tombstones: r.get(4),
            oldest_change_secs: r.get(5),
            ledger,
        })
    }
}
