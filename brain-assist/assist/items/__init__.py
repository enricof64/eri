# SPDX-License-Identifier: AGPL-3.0-only
"""One read-model of the person's tasks and tickets (`GET /v1/items`).

Storage is NOT unified: a task is a VTODO on the person's own task store, a
ticket a row of the work space it belongs to. This package only reads both AS
the person and puts them in one shape, so the apps and the dashboard filter one
list. Writes keep going to `/v1/tasks/*` and the work ticket routes."""
