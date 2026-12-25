# 15. The assistant has a name per person; ERI stays the platform

Status: accepted.

## Context

"ERI" named two things: the platform (modules ERI Brain, Mail, Code, Chat..., the CLI, the MCP servers, the admin pages)
and the conversational agent a person talks to. The agent's name was one instance setting (`assistant_name`, default
`ERI`). A household or a team wants each person to call their own assistant what they like, on every surface.

## Decision

- ERI remains the fixed name of the software, the modules, the CLI, the MCP servers and the technical documentation.
  The assistant's name is per person: `brain_users.assistant_name text NULL` (migration 0042, nullable, no default).
- Resolution order: the person's value, then the instance setting, then `ERI`. NULL means "follow the instance", so
  every existing install keeps today's behaviour.
- ONE validator, `packages/brain_core/assistant_name.py` (`clean_assistant_name`, `check_assistant_name`, `RESERVED`,
  `MAX_LEN`): NFC; letters, combining marks, digits, the plain space, the hyphen and the two apostrophes; 1-24
  characters; at least one letter; a short reserved list is refused. Control, format and bidirectional characters,
  markup, braces, quotes and invisible filler letters are refused.
- The name is untrusted even once cleaned. It is validated on write (the person's own setting AND the instance
  setting) and again on read (the registry, the instance value, what brain-assist serves). It is injected with fixed
  wording and never concatenated into a template that is formatted a second time. Clients isolate it for
  bidirectional text when they render it.
- API: `PUT /v1/users/{id}/assistant-name` (eri-brain-api; the person or an administrator) and `PUT /v1/me/assistant-name`
  (brain-assist; the caller, which forwards to the service-only `PUT /v1/internal/users/{id}/assistant-name` because the
  service credential is not an administrator). A refused name is a 422 with a stable code `assistant_name.<reason>`, reasons
  `empty | too_long | invalid_chars | no_letter | reserved | invalid_type`. `GET /v1/me` returns `assistant_name`
  (resolved for the caller) and `assistant_name_source` (`user | instance | default`).
- brain-assist: `config.assistant_name(person=None)` resolves for the person given, else for the current one
  (`config.CURRENT_PERSON`, set where a request is authenticated, and by `config.use_person` in jobs).

## Consequences

Export and erase include the column. Surfaces (prompts, notifications, clients) read the resolved name; none of them
needs to know where it came from. A name written straight into the database that is not clean is served as if unset.
