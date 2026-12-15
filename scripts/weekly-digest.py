#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Weekly proactive digest: scans memories + recent journal for upcoming
deadlines, payments and commitments, writes the digest as a journal entry
(tagged 'digest') and pushes an Unraid notification."""
import os
import json, re, subprocess, urllib.request
from datetime import date, timedelta
import _secrets

LLM_KEY = _secrets.llm_key()

ERI_BRAIN_API_URL = "http://localhost:8050"

# Second Brain REST auth: transparently add the bearer token (from
# cron-tokens.env) to every request aimed at eri-brain-api. LLM calls keep
# their own Authorization header.
def _load_rest_token():
    try:
        for line in open(_secrets.ENV_FILE):
            if line.startswith("BRAIN_REST_TOKEN="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""

class _BrainAuth(urllib.request.BaseHandler):
    _tok = _load_rest_token()
    def http_request(self, req):
        if self._tok and req.full_url.startswith(ERI_BRAIN_API_URL) and not req.has_header("Authorization"):
            req.add_header("Authorization", f"Bearer {self._tok}")
        return req
urllib.request.install_opener(urllib.request.build_opener(_BrainAuth))

LLM_URL  = _secrets.llm_chat_url()
USER     = _secrets.owner()

def api(path):
    with urllib.request.urlopen(f"{ERI_BRAIN_API_URL}{path}", timeout=30) as r:
        return json.load(r)

def llm(prompt, max_tokens=4000):
    req = urllib.request.Request(LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({"model": _secrets.llm_model(), "max_tokens": max_tokens, "temperature": 0.2,
                         "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=180) as r:
        msg = json.load(r)["choices"][0]["message"]
    return msg.get("content") or msg.get("reasoning_content") or ""

def main():
    today = date.today()
    mems = api(f"/v1/memories/?user_id={USER}").get("results", [])
    mem_lines = "\n".join(f"- {m.get('memory','')}" for m in mems
                          if (m.get("metadata") or {}).get("type") not in ("coding_session", "coding_lesson")
                          and (m.get("metadata") or {}).get("trust") != "untrusted")[:12000]
    week_ago = (today - timedelta(days=14)).isoformat()
    journal = api(f"/v1/journal/?user_id={USER}&date_from={week_ago}&limit=30").get("results", [])
    jr_lines = "\n".join(f"- {e.get('memory','')}" for e in journal
                         if "digest" not in ((e.get("metadata") or {}).get("tags") or []))[:4000]

    prompt = (
        f"Today is {today.isoformat()}. Below are {_secrets.owner_name()}'s personal memories and recent journal.\n"
        "Write a short weekly digest in plain text (no markdown headers), max 12 lines:\n"
        "1. UPCOMING: deadlines, renewals, payments due in the next ~30 days (with dates if known)\n"
        "2. OPEN LOOPS: things that look unfinished or need a decision\n"
        "Be concrete, skip anything with no action needed. If a section is empty write 'nothing'.\n\n"
        f"MEMORIES:\n{mem_lines}\n\nRECENT JOURNAL:\n{jr_lines}\n\nDigest:"
    )
    digest = llm(prompt).strip()
    digest = re.sub(r'\n{3,}', '\n\n', digest)[:2500]
    if not digest:
        return

    body = json.dumps({"text": f"Weekly digest:\n{digest}", "tags": ["digest"],
                       "user_id": USER, "source_ui": "cron"}).encode()
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}/v1/journal/", method="POST",
        headers={"Content-Type": "application/json"}, data=body)
    urllib.request.urlopen(req, timeout=30)

    subprocess.run(["/usr/local/emhttp/webGui/scripts/notify",
                    "-s", f"{_secrets.mail_prefix()} — weekly digest",
                    "-d", digest[:600], "-i", "normal"], check=False)

def _cron_push(job: str, rc: int, t0: int) -> None:
    import time as _t
    try:
        now = int(_t.time()); dur = now - t0; pg = "http://127.0.0.1:9091"
        urllib.request.urlopen(urllib.request.Request(
            f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}/instance/{job}",
            data=f"cron_exit_code {rc}\ncron_duration_seconds {dur}\ncron_last_run_timestamp {now}\n".encode(),
            method="POST"), timeout=5)
        if rc == 0:
            urllib.request.urlopen(urllib.request.Request(
                f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}_ok/instance/{job}",
                data=f"cron_last_success_timestamp {now}\n".encode(), method="POST"), timeout=5)
    except Exception:
        pass

if __name__ == "__main__":
    import time as _time; _t0 = int(_time.time()); _rc = 1
    try:
        main(); _rc = 0
    finally:
        _cron_push("second_brain_digest", _rc, _t0)
