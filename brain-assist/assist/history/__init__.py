# SPDX-License-Identifier: MPL-2.0
"""Server-side conversation history shared by every channel (app chat, side-key
Assist, voice, WhatsApp, OpenAI-compatible API). See SPEC §16.

- `store`: storage interface + SQLite implementation (FTS5 search);
- `migrations`: tiny versioned migration runner;
- `service`: channel -> conversation mapping, context, titles, summaries,
  export/import;
- `routes`: public REST API `/v1/history/*` (versioned contract).
"""
