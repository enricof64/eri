-- 0043_ticket_quarantine.sql
--
-- Quarantine of external tracker text (SECURITY.md «Tracker sync (public repos)»). An issue or a comment that the
-- tracker sync brings in from someone who is not a collaborator of the repository is stored with `quarantine =
-- 'pending'` and hidden from every agent-facing route until a person approves it (NULL) or dismisses it ('dismissed':
-- hidden for good, nothing is deleted).
--
-- * `brain_tickets.sync_gate` ('trusted' | 'external') records what the sync's trust gate decided for the
--   issue's author when the ticket was created, whatever happened to it afterwards (an approval clears the
--   quarantine, not this). The outbound rules read it: a ticket that came from a stranger never auto-sends.
--   NULL = synced before 0043 or not from a tracker (the outbound rules then fall back to `trust`).
-- * ONE nullable column per table (a metadata-only ALTER, like 0006, 0009 and 0011): NULL = visible, so every existing
--   row keeps its meaning and nothing is backfilled. Older images select named columns and never see it: on such an
--   image a quarantined row reads as visible again (see the rollback note).
-- * Two partial indexes, on the quarantined rows only (the owner's review list and the digest's count); empty at
--   creation, so they cost nothing on a live table.
-- * IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0043_ticket_quarantine.sql.

ALTER TABLE brain_tickets ADD COLUMN IF NOT EXISTS quarantine text
    CHECK (quarantine IN ('pending', 'dismissed'));
ALTER TABLE brain_ticket_comments ADD COLUMN IF NOT EXISTS quarantine text
    CHECK (quarantine IN ('pending', 'dismissed'));

ALTER TABLE brain_tickets ADD COLUMN IF NOT EXISTS sync_gate text
    CHECK (sync_gate IN ('trusted', 'external'));

CREATE INDEX IF NOT EXISTS brain_tickets_quarantine_idx
    ON brain_tickets (project_id) WHERE quarantine IS NOT NULL;
CREATE INDEX IF NOT EXISTS brain_ticket_comments_quarantine_idx
    ON brain_ticket_comments (ticket_id) WHERE quarantine IS NOT NULL;
