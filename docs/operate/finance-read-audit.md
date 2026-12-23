# ERI Finance: the per-person read audit

Every read the finance service answers for an identified person leaves one record: **who** (the verified person), **what** (the route
template and the *names* of the query parameters the route declares), **when**, the HTTP status, a **row-count bucket** (0, 1-9, 10-99,
100-999, 1000+) and the duration. It never holds a query value, a search term, a path value (the template is stored, not
`/accounts/<id>/bank`), an amount or any part of the response. A parameter name the route does not declare is only counted
(`unknown_params`), so nothing can be smuggled into the audit through a made-up name.

* Table `finance.read_audit` (`native/schema_readaudit.sql`, rollback `schema_readaudit_rollback.sql`), created on first write.
* The person reads their **own** records: `GET /app/view/v1/audit/reads?limit=50&before=<id>` (hidden from the OpenAPI document, behind
  the view flag). There is no parameter to name somebody else.
* The person is the one `identity.identify` verified (the broker's signed identity). A request that was never identified (401, 503,
  public routes such as `/health`) has no person and writes nothing.
* A failing audit store never fails or slows a read (2 s write timeout, the type of the error is logged, never its text).
* Retention: `FINANCE_READ_AUDIT_RETENTION_DAYS` (default 365). Old rows are removed at most once an hour by the service itself;
  `docker exec finance-agent /usr/local/bin/python3 -m finance_agent.readaudit purge [--days N]` does it on demand.
* Off with `FINANCE_READ_AUDIT=0` (default on). Without a native store DSN the service still logs one structured line per read
  (`finance.audit.read`: an opaque 8-character ref of the person, route template, parameter names, status, bucket, milliseconds).

Tests: `tests/test_read_audit.py` (canary strings in values, undeclared names and path ids; own-rows-only; retention),
`brain-assist/tests/test_finance_e2e.py` (the audit names the signed person) and `tests-realdb/test_finance_real.py` (on a real Postgres).
