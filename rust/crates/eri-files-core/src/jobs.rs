// SPDX-License-Identifier: MPL-2.0
//! The job table: idempotent stages of the document pipeline, in SQLite.
//!
//! A job is `(item, stage, content hash)`: queuing the same triple twice is a no-op, so a rescan, a
//! restart or a retry never does the work twice, and a new version of a document (new hash)
//! naturally gets its own jobs. A crash leaves jobs in `running`; start-up puts them back.

use crate::model::Result;
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::{Connection, OptionalExtension, params};

/// The stages, in order. `index` (stage 6) is off unless an indexer is configured.
pub const STAGES: [&str; 6] = ["dedup", "extract", "ocr", "classify", "decide", "index"];

pub fn next_stage(stage: &str) -> Option<&'static str> {
    let i = STAGES.iter().position(|s| *s == stage)?;
    STAGES.get(i + 1).copied()
}

pub const MAX_ATTEMPTS: i64 = 5;

#[derive(Clone, Debug)]
pub struct Job {
    pub id: i64,
    pub item: i64,
    pub stage: String,
    pub hash: Vec<u8>,
    pub attempts: i64,
}

/// Queue a stage for `(item, hash)`; a repeat is ignored.
pub fn enqueue_in(c: &Connection, item: i64, stage: &str, hash: &[u8]) -> Result<()> {
    let now = now_secs();
    c.execute(
        "INSERT OR IGNORE INTO job(item,stage,hash,created,updated) VALUES(?1,?2,?3,?4,?4)",
        params![item, stage, hash, now],
    )?;
    Ok(())
}

impl Store {
    pub fn enqueue(&self, item: i64, stage: &str, hash: &[u8]) -> Result<()> {
        let c = self.writer()?;
        enqueue_in(&c, item, stage, hash)
    }

    /// Take the oldest ready job (marks it `running`).
    pub fn claim_job(&self) -> Result<Option<Job>> {
        let c = self.writer()?;
        let now = now_secs();
        let j = c
            .query_row(
                "SELECT id,item,stage,hash,attempts FROM job WHERE state='pending' AND not_before<=?1 ORDER BY id LIMIT 1",
                [now],
                |r| {
                    Ok(Job {
                        id: r.get(0)?,
                        item: r.get(1)?,
                        stage: r.get(2)?,
                        hash: r.get(3)?,
                        attempts: r.get(4)?,
                    })
                },
            )
            .optional()?;
        if let Some(j) = &j {
            c.execute(
                "UPDATE job SET state='running',updated=?1 WHERE id=?2",
                params![now, j.id],
            )?;
        }
        Ok(j)
    }

    /// `done` (and queue the next stage), or `skipped` (the stage does not apply: nothing follows
    /// unless `next` says so).
    pub fn finish_job(&self, job: &Job, state: &str, next: Option<&str>) -> Result<()> {
        let c = self.writer()?;
        c.execute(
            "UPDATE job SET state=?1,error=NULL,updated=?2 WHERE id=?3",
            params![state, now_secs(), job.id],
        )?;
        if let Some(n) = next {
            enqueue_in(&c, job.item, n, &job.hash)?;
        }
        Ok(())
    }

    /// A failed attempt: back off exponentially, give up after `MAX_ATTEMPTS`.
    pub fn fail_job(&self, job: &Job, error: &str) -> Result<()> {
        let c = self.writer()?;
        let attempts = job.attempts + 1;
        let now = now_secs();
        let (state, nb) = if attempts >= MAX_ATTEMPTS {
            ("failed", 0)
        } else {
            ("pending", now + 30 * (1_i64 << attempts.min(10)))
        };
        let msg: String = error.chars().take(300).collect();
        c.execute(
            "UPDATE job SET state=?1,attempts=?2,not_before=?3,error=?4,updated=?5 WHERE id=?6",
            params![state, attempts, nb, msg, now, job.id],
        )?;
        Ok(())
    }

    /// Put jobs a crash left `running` back in the queue.
    pub fn reset_running_jobs(&self) -> Result<usize> {
        let c = self.writer()?;
        Ok(c.execute("UPDATE job SET state='pending' WHERE state='running'", [])?)
    }

    pub fn job_counts(&self) -> Result<Vec<(String, String, i64)>> {
        self.read(|c| {
            let mut st = c.prepare(
                "SELECT stage,state,count(*) FROM job GROUP BY stage,state ORDER BY stage,state",
            )?;
            let v = st
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
                .collect::<std::result::Result<Vec<_>, _>>()?;
            Ok(v)
        })
    }

    /// Queue the whole pipeline for every live file that has no job yet (used by `adopt`/`rebuild`,
    /// which index the tree without sending it through `commit_put`).
    pub fn enqueue_all_unprocessed(&self, space: i64) -> Result<usize> {
        let c = self.writer()?;
        let now = now_secs();
        let n = c.execute(
            "INSERT OR IGNORE INTO job(item,stage,hash,created,updated)
             SELECT id,'dedup',hash,?2,?2 FROM item WHERE space=?1 AND deleted=0 AND is_dir=0 AND hash IS NOT NULL AND size>0",
            params![space, now],
        )?;
        Ok(n)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::mk;

    #[test]
    fn jobs_are_idempotent_and_back_off() {
        let (_b, s, _sp) = mk();
        s.enqueue(1, "dedup", b"h1").unwrap();
        s.enqueue(1, "dedup", b"h1").unwrap();
        s.enqueue(1, "dedup", b"h2").unwrap();
        let j = s.claim_job().unwrap().unwrap();
        assert_eq!(j.stage, "dedup");
        s.fail_job(&j, "boom").unwrap();
        // backed off: not ready now, the other hash is
        let j2 = s.claim_job().unwrap().unwrap();
        assert_ne!(j2.hash, j.hash);
        s.finish_job(&j2, "done", next_stage(&j2.stage)).unwrap();
        let j3 = s.claim_job().unwrap().unwrap();
        assert_eq!(j3.stage, "extract");
        assert_eq!(s.reset_running_jobs().unwrap(), 1);
    }
}

impl Store {
    /// Run the pipeline again for one item: forget its jobs for the current content and queue stage 1.
    pub fn requeue(&self, item: i64) -> Result<()> {
        let m = self.get(item)?.ok_or(crate::model::Error::NotFound)?;
        let Some(h) = m.hash else { return Ok(()) };
        let c = self.writer()?;
        c.execute(
            "DELETE FROM job WHERE item=?1 AND hash=?2",
            params![item, h],
        )?;
        enqueue_in(&c, item, "dedup", &h)
    }

    /// The write connection for the small queries of the server's own tables.
    pub fn writer_conn(&self) -> Result<std::sync::MutexGuard<'_, rusqlite::Connection>> {
        self.writer()
    }
}
