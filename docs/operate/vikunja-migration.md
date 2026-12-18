# Migrating tasks from Vikunja to CalDAV (optional)

Most installations never need this. If a person already keeps tasks in Vikunja and wants them in their
CalDAV task lists, brain-assist ships a one-shot, read-only-on-the-source script.

```
docker exec -e VIKUNJA_TOKEN=... brain-assist python -m assist.tasks.migrate \
    --user <user-id> --vikunja-url http://vikunja:3456            # dry run
docker exec -e VIKUNJA_TOKEN=... brain-assist python -m assist.tasks.migrate \
    --user <user-id> --vikunja-url http://vikunja:3456 --apply    # write
```

- The token is the person's own Vikunja API token, passed only through `VIKUNJA_TOKEN`.
- The target is that person's CalDAV (their `tasks`, `caldav` or `nextcloud` connector).
- A project becomes a list with the same name (created if missing). `--map "Inbox=Reminders"` sends a
  project to an existing list instead.
- Labels, due and start dates, reminders, priority, repeat, done state and subtasks are carried over.
- It is idempotent: every task gets the UID `vikunja-<id>@<host>`, and a task already present in the target
  list is skipped, so running it again only adds what is new.
- Nothing is changed or deleted in Vikunja.

Run it once per person. It does not assume any particular history: an empty Vikunja account migrates nothing.
