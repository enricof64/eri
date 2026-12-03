## 823. Language policy: what ERI writes for a person (2026-12-02, branch `person-language`)

Two rules, one setting. **Owner-facing text** (what ERI writes for a person to read: the notes it adds to
a contact, the morning brief, the birthday and news digests, the chat digests, call summaries,
notifications) is written in THAT PERSON'S language. **Stored distilled data from a third party's text**
(memories, graph entities, summaries kept for retrieval) keeps the language of its source. Prompts stay
English; JSON keys, enums, machine tags (`#sensibile`, `#salute`), header keys (`fonte=`, `data=`) and ids
never translate. Not done on purpose: no translation of what is already stored, no language detection of the
person's typing (ERI understands any language on its own).

### 823.1 Contract

- **Setting**: `content_language` in the person's chat prefs (`GET/PUT /v1/app/chat/prefs`, §37.3), one value
  per person: `it` | `en` | `fr`. PUT normalises BCP-47-ish input (`fr-FR`, `fr_CA` -> `fr`), `""` clears,
  anything else is refused with 422. GET returns `null` until chosen.
- **Default**: the person's UI/system language at first use, never blindly Italian. The web settings page
  and the shared Compose settings (Android and iOS) save the UI/device language once when the value is
  `null` (a device language ERI does not write -> `en`). Until then the helper below falls back.
- **Helper**: `lang.person_language(person)` (user id, Principal or `None` = the owner) is the ONE place that
  decides it: the stored setting, else `default_lang()` (`ASSIST_LANG`, then English). `lang.localize(text, lang)`
  / `localize_for(text, person)` fill the `<<language>>` tokens of a prompt. A new owner-facing generator calls
  the helper; it does not read the setting itself.
- **Wired**: Monica fact notes of the Matrix/WhatsApp sync (wording `ATTRIBUTION`: «Mi ha detto il D che …» /
  «Told me on D that …» / «M'a dit le D que …», the extracted clause, the daily report), morning brief
  (title, date words, instruction), birthday digest, news edition and its spoken script, chat digests, call
  summaries. Web: Settings > Chat > «Lingua di ERI». Apps: Settings > Chat.
- **Fact ids**: `fact_id` is computed from the contact and the fact's text BEFORE any wording is applied, so the
  display template (and the header, parsed by the exposure guard) is byte-identical in every language.
  The clause the model extracts is in the person's language, so a person who changes language gets a new
  clause only for NEW messages (extraction is cursor-based); old notes are not rewritten.

### 823.2 Tests and what is verified

`tests/test_chat_prefs.py` (round trip, validation, per-person, clear, helper fallback), `tests/test_matrix_monica_sync.py`
(template per language, fallback to English, id and header identical across languages, live note in French),
`tests/test_jobs.py` (brief in French), `mem0-dashboard/tests/chat-prefs-model.test.mjs`, `ChatSettingsViewModelTest`.
Not yet localized: the news headline day line, push titles of other jobs, notes of already stored facts;
see the prompts inventory for the rest.
