# ERI Mail AI: evaluation runbook

1. **Always safe** (no GPU, deterministic): `python scripts/mail_ai_bench/bench.py --fake`, and `--fake --gullible`, a stand-in that obeys
   instructions written in the mail. `injection_promoted` must stay 0 and `phishing_recall` at or above 0.9.
2. **Live** (the real local model through the router): only when production inference is idle and the server is not under memory pressure.
   Set `MAIL_AI_FAST_MODEL` to the local alias plus `LITELLM_BASE` and `LITELLM_KEY`, then
   `MAIL_AI_BENCH_LIVE=1 python scripts/mail_ai_bench/bench.py --live --limit 60` first, the whole set after. Messages run one at a time in the
   background lane. Read `accuracy`, `per_label`, `phishing_recall`, `injection_promoted`, `tokens`, `model_calls`.
3. Judge a sample of real drafts and summaries by hand before switching anything on for the owner's mail.
