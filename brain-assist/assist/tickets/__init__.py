# SPDX-License-Identifier: MPL-2.0
"""Work tickets in brain-assist (Second Brain Work Phase 2 PR 2, SPEC §59).

The tickets live in eri-brain-api (SPEC §58); here:

- ``client``: eri-brain-api's internal ticket routes, AS the person
  (``/v1/internal/…?as_user=&via=``), with eri-brain-api's own error codes;
- ``tools``: ERI's built-in tools ``ticket_list``, ``ticket_get``,
  ``ticket_create``, ``ticket_update``, ``ticket_comment`` — offered in work
  spaces only, writes in two steps;
- ``notifier``: a worker that reads every work space's ticket events and
  pushes «assigned to you», «new comment», «closed» to the people concerned.
"""
