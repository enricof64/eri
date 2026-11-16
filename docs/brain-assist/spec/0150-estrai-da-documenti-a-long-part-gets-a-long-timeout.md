## 150. `estrai_da_documenti`: a long part gets a long timeout (2026-11-03, branch `fix/extract-timeout`)

**Symptom.** Asked about a mortgage, ERI found the right contract (a ~220k-character bank credit offer) and ran `estrai_da_documenti` twice. Every field came back «not found», with «had an extraction error» on exactly the long documents, and nothing in the logs.

**Cause.** Each document part is up to `max_tokens_doc` tokens (24k by default). `extract_part` called `llm.chat` without a timeout, so on the base model it got the chat default `LLM_TIMEOUT_S` (30 s). Prefill of a 24k-token part alone takes ~25 s at the measured rate, and more when the GPU is shared, so every part timed out. The `ApiError` was swallowed with no log line. Re-running the same part with a 600 s timeout returned the early-repayment clause and the monthly payment correctly.

**Change.**
- `extract_part` passes `timeout=PART_TIMEOUT_S` (600 s). It is a background job, so a slow part costs only wall-clock time.
- A failed part now logs a warning with the error code: an LLM error or invalid JSON, plus the part size. An extraction error is no longer silent.

**Tests.** `test_extract_part_uses_a_long_timeout`.

