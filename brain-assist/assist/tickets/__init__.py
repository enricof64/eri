# SPDX-License-Identifier: AGPL-3.0-only
"""Work tickets in brain-assist (Second Brain Work Phase 2 PR 2, SPEC §59).

The tickets live in mem0-api (SPEC §58); here:

- ``client``: mem0-api's internal ticket routes, AS the person
  (``/v1/internal/…?as_user=&via=``), with mem0-api's own error codes;
- ``tools``: ERI's built-in tools ``ticket_list``, ``ticket_get``,
  ``ticket_create``, ``ticket_update``, ``ticket_comment`` — offered in work
  spaces only, writes in two steps;
- ``notifier``: a worker that reads every work space's ticket events and
  pushes «assigned to you», «new comment», «closed» to the people concerned.
"""
