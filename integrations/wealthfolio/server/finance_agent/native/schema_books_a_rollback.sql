-- Rolls back slice A of the books (security_allocation). Only the overlay is lost: the activities and the bank movements are untouched.
-- Undo the allocations from the app first: each one corrected the fee of its purchase, and unlinking restores it; the outflows keep
-- counting as «invested» only while the allocations exist.
DROP TABLE IF EXISTS finance.security_allocation;
DROP TABLE IF EXISTS finance.security_link;
DELETE FROM finance.schema_version WHERE version = 970;
