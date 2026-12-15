## 940. Readable mail text: link unwrapping and tracker removal (2026-12-15, branch `feat/mail-text-clean`)

A mail body turned into text for a person or a model used to carry kilometre-long links (link-protection wrappers, click trackers), tracking pixels and image placeholders. Documents built from it (PDF, chronology, summary) were unreadable, the model paid tokens for blobs, and the real destination was hidden. `assist/mail_text.py` is the one cleaner.

### 940.1 Contract

- **API** (pure, no network, no new dependency; HTML via stdlib `html.parser`): `clean_mail_text(text, html=None, *, collapse_quotes=False) -> str`; `clean_mail_text_report(...) -> CleanResult(text, links)` (each `LinkChange` has `kind` kept/unwrapped/shortened/marker/dropped, the first 200 characters of the original, the result); `clean_links(text)` (link work only, for text that is not a mail body); `body_text(body, raw=False, collapse_quotes=False)` (the entry point the mail code uses). When `html` is given it wins over `text`. A plain body that contains HTML tags is converted too.
- **Wrappers unwrapped to the real destination**: mailinblack `securelink`, Outlook SafeLinks (every region), Proofpoint URL Defense v1/v2/v3 (v3 `*` escapes decoded from the trailing table), Google `url?q=`/`url?url=`, Barracuda `cudasvc.com`, generic `redirect`/`click`/`track`/... paths with a `url`/`u`/`redirect*`/`target`/`dest` parameter. Up to 5 nested levels. The target must be http(s) with a host, no credentials, no whitespace. A wrapper missing its second mandatory parameter (a truncated link) is **not** trusted. Mimecast links carry no target: always a marker.
- **A wrapper that cannot be decoded becomes `[link: domain]`** (the wrapper's domain), never the blob.
- **Tracking parameters** (utm_*, fbclid, gclid, msclkid, mc_*, mkt_tok, _hsenc, ...) are dropped from every kept link; the other parameters and their order are untouched. The list extends `news/rank.py` (a separate list on purpose: that one ranks feed items).
- **Length cap `MAX_URL = 120`**: no URL longer than that is emitted. After a word on the same line it becomes `word (domain/…)`; alone `[link: domain]`; a markdown link becomes `[text — domain]`. A short real link is kept as sent (`<url>` stays `<url>`), so the person can still follow it. Non-http schemes (`mailto:`, `ftp:`) are left alone; in HTML a `javascript:`, `#` or `tel:` href leaves only the anchor text.
- **Removed**: tracking pixels and image links (by extension or pixel-like path), `<img>`, `[image: ...]`, `[cid:...]`, markdown images, `*bold*` markers, blank runs, `script`/`style`. **Mailing-list footer**: only the last paragraph, at most 700 characters and 9 lines, containing an unsubscribe/view-in-browser phrase (EN/FR/IT) AND a link; it becomes `[mailing-list footer removed]`. A personal sentence without a link is never touched.
- **`collapse_quotes`** folds `>` blocks of 3+ lines, or any block right after an attribution line ("Le ... a écrit :", "On ... wrote:", "Il ... ha scritto:", also split over two lines), into `[quoted text omitted: N lines]`. Default off; on for the triage snippet.
- Names, dates, phone numbers and addresses are never touched. Idempotent: cleaning the output again changes nothing. Input is capped at 2,000,000 characters; no nested quantifiers (1 MB blobs clean in well under a second).

### 940.2 Where it is wired

`mail_read`, `mail_show` (the person's view), `mail_triage` snippet (with `collapse_quotes`), mail intake, mail profile replies and the autoreply read the body through `mail_text.body_text`. The documents ERI builds from a mail (PDF, chronology, summary) are made from what `mail_read` returned, so they are clean at the source. `convert_file` converts the ORIGINAL attachment or artifact and is deliberately not touched; neither are outgoing drafts and mail cards (text the model or the person wrote). The Gmail/Google MCP converters feed `Message.body` and are cleaned downstream.

- **Switch**: `MAIL_TEXT_CLEAN`, default on; `off` (also `0`, `false`, `no`, `raw`) restores the old conversion everywhere.
- **`raw`**: `mail_read(raw=true)` and `mail_show(raw=true)` return the legacy conversion (the text as sent, for verbatim evidence). The legacy HTML conversion has never kept link targets.

### 940.3 Tests

`tests/test_mail_text.py` (synthetic data, example.com/example.fr): every wrapper, all SafeLinks regions, v3 star escapes, nested, truncated, non-http schemes, IDN/punycode, long URLs, `<url>` autolinks, markdown links, HTML with pixels and anchors, placeholders, footers (kept and removed), quote chains in French, English and Italian, idempotence, 1 MB pathological inputs under a time cap, a property that no output line holds a URL over the cap, env switch. `tests/test_mail.py::test_read_cleans_links_and_raw_keeps_them` covers the tool.

**Not verified live** (no mailbox was read): behaviour on real tenants' links; Proofpoint v3 escape decoding follows the documented format, checked only against synthetic examples; Outlook-style quoted headers ("De : ... Envoyé : ...") are not folded.
