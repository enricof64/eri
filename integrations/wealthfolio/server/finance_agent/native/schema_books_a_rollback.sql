-- Rolls back slice A of the books (security_link). Only the overlay is lost: the activities and the bank movements are untouched.
-- Confirmed links also have a one-sided finance.transfer_link; undo them from the app before rolling back, or those outflows keep
-- counting as «invested» until the person unlinks them there.
DROP TABLE IF EXISTS finance.security_link;
DELETE FROM finance.schema_version WHERE version = 970;
