# SPDX-License-Identifier: MPL-2.0
"""Frames of the "ERI Code: long tasks and questions" demo. Runs INSIDE the browser-agent image, no network.
The REAL chat page (chat.html): (1) the Code page, the list of sessions with status, mode, queue, cost and the interrupted
or archived ones, then the new-session form (mode, first message); (2) a chat turn that ends
with the multi-question card (`ask_user`, up to 8 questions, one page each). Synthetic data only (Alex, "Sample Project",
invented tasks); /assist/ calls are stubbed, the Code session's event stream is a canned one, the assistant WebSocket is
scripted, the fake clock makes the capture repeatable. The caption strip at the top is added by this script.
Usage: capture_code_tasks.py REPO_DIR OUT_DIR [FPS]"""
import asyncio, json, sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from playwright.async_api import async_playwright
from demo_common import BASE_CONV, CAP_JS, T0, deltas, open_context, serve

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
fps = float(sys.argv[3]) if len(sys.argv) > 3 else 8
CLOCK0 = datetime.fromtimestamp(T0 / 1000, tz=timezone.utc)   # a datetime: a bare number is read as seconds by Playwright
DUR = 13500
ASK_AT = 7600          # from here: a new chat with the multi-question card

CAPTIONS = [
    (0, "ERI Code: long-running tasks, each in its own session"),
    (1800, "Status, mode, queue position and cost at a glance"),
    (3600, "An interrupted or archived session can be resumed"),
    (5000, "Start a new one: pick how much freedom it gets"),
    (ASK_AT, "A vague request? ERI asks several questions first"),
    (10000, "One page per question, answer by tapping"),
]

NOW = T0 / 1000
def sess(i, title, status, mins, **k):
    return {"id": i, "title": title, "path": "sample-project", "branch": f"task/{i}", "updated": NOW - mins * 60, "status": status,
            "session_mode": "classic", "conversation_id": f"cc-{i}", "cost": None, **k}
SESSIONS = [
    sess("s1", "Refactor the export module", "running", 2, session_mode="semi_auto", cost={"amount": 0.42, "currency": "EUR", "estimated": True}),
    sess("s2", "Add dark mode to the settings page", "queued", 9, queue={"position": 2, "length": 3}),
    sess("s3", "Migrate the tests to the new runner", "waiting_approval", 14, session_mode="plan", plan_state="proposed"),
    sess("s4", "Upgrade dependencies", "idle", 38, error={"code": "runner.restart", "message": ""}, resumable=True,
         budget={"max_llm_calls": 40, "wall_s": 1200, "prompt_llm_calls": 18, "prompt_elapsed_s": 370}, cost={"amount": 0.31, "currency": "EUR", "estimated": True}),
    sess("s5", "Fix the flaky login test", "idle", 60 * 30, parked=True),
    sess("s6", "Write the API docs", "finished", 60 * 50, cost={"amount": 0.58, "currency": "EUR", "estimated": True}),
]
S4 = SESSIONS[3]
def ev(seq, type_, **k): return {"seq": seq, "type": type_, **k}
S4_EVENTS = [
    ev(1, "status", status="running"),
    ev(2, "user_message", text="Upgrade the dependencies and fix the deprecation warnings."),
    ev(3, "step", step={"id": "t1", "kind": "tool", "name": "read_file", "args": "package.json", "status": "ok", "ms": 90}),
    ev(4, "step", step={"id": "t2", "kind": "tool", "name": "run_command", "args": "npm outdated", "status": "ok", "ms": 2100}),
    ev(5, "text_delta", delta="12 packages are outdated. I am upgrading them in groups, starting with the build tools."),
    ev(6, "usage", llm_calls=18, input=52000, output=7400, prompt_llm_calls=18, prompt_elapsed_s=370, budget={"wall_s": 1200, "max_llm_calls": 40}),
    ev(7, "done", status="error", error_code="runner.restart", error="runner restart"),
]
S4_RESUMED = [
    ev(8, "status", status="running"),
    ev(9, "user_message", text="Continue."),
    ev(10, "step", step={"id": "t3", "kind": "tool", "name": "run_command", "args": "npm install --save-dev vite@latest", "status": "running"}),
]
def sse(events): return "".join(f"id: {e['seq']}\ndata: {json.dumps(e)}\n\n" for e in events)

ASK = {"id": "ask_demo1", "questions": [
    {"title": "Scope", "question": "Which part of Sample Project should the task touch?", "multi": True, "allow_other": True,
     "options": [{"label": "Web client", "description": "The pages and components"}, {"label": "API", "description": "Routes and models"}, {"label": "Docs"}]},
    {"title": "Tests", "question": "What should be tested?", "options": [{"label": "Unit tests only"}, {"label": "Unit and end-to-end"}, {"label": "None"}]},
    {"title": "Branch", "question": "Where should the work go?", "options": [{"label": "A new branch"}, {"label": "The current branch"}]},
    {"title": "Mode", "question": "How much freedom should the agent have?",
     "options": [{"label": "Plan first", "description": "Show a plan, wait for approval"}, {"label": "Ask for each action"}, {"label": "Automatic"}]},
    {"title": "Deadline", "question": "When do you need it?", "options": [{"label": "Today"}, {"label": "This week"}, {"label": "No rush"}]}]}
TASK = "Upgrade the dependencies and fix the warnings."
PROMPT = "I need a new task for Sample Project. Ask me what you need first."
LEAD = "Happy to set it up. A few quick questions first:"
SCRIPT = [{"at": 100, "ev": {"type": "turn_started", "conversation_id": "c-new"}}]
d, t_end = deltas(LEAD, 400, 90)
SCRIPT += d + [{"at": t_end + 50, "ev": {"type": "text_done", "text": LEAD}},
               {"at": t_end + 150, "ev": {"type": "done", "conversation_id": "c-new", "message_id": "m2", "timings": {"total": 1500}}}]
NEWC = {**BASE_CONV, "id": "c-new", "title": "New coding task", "updated_at": NOW, "created_at": NOW, "project_id": None}
NEW_MSGS = [{"id": "m1", "seq": 1, "role": "user", "content": PROMPT, "created_at": NOW - 5},
            {"id": "m2", "seq": 2, "role": "assistant", "content": LEAD, "created_at": NOW, "ask": ASK, "timings": {"total": 1500}}]
OLD = [{**BASE_CONV, "id": "c-old1", "title": "Summary of the meeting notes", "updated_at": NOW - 3600 * 5},
       {**BASE_CONV, "id": "c-old2", "title": "Birthday gift ideas for Sam", "updated_at": NOW - 3600 * 27}]


async def main():
    out.mkdir(parents=True, exist_ok=True)
    base = serve(repo)
    st = {"done": False, "resumed": False}

    def handler(path, meth, body, url):
        if path == "/assist/v1/me": return {"user_id": "alex", "display_name": "Alex", "assistant_name": "ERI"}
        if path == "/assist/v1/history/projects": return {"results": []}
        if path == "/assist/v1/history/conversations" and meth == "POST": return {**NEWC, "title": ""}
        if path == "/assist/v1/history/conversations": return {"results": ([NEWC] if st["done"] else []) + OLD, "next_before": None}
        if path == "/assist/v1/history/conversations/c-new": return {"conversation": NEWC, "messages": NEW_MSGS, "has_more": False}
        if path == "/assist/v1/history/conversations/cc-s4":
            return {"conversation": {**BASE_CONV, "id": "cc-s4", "category": "code", "title": S4["title"], "updated_at": NOW, "code": {"session_id": "s4"}},
                    "messages": [], "has_more": False}
        if path == "/assist/v1/history/categories": return {"counts": {}}
        if path == "/assist/v1/agents": return {"results": []}
        if path == "/assist/v1/code/sessions": return {"results": SESSIONS}
        if path == "/assist/v1/code/projects": return {"results": [{"path": "sample-project", "name": "Sample Project", "git": True, "project": {"name": "Sample Project"}}]}
        if path == "/assist/v1/code/models": return {"results": [], "defaults": {}}
        if path == "/assist/v1/code/sessions/s4": return {**S4, "status": "running" if st["resumed"] else "idle"}
        if path == "/assist/v1/code/sessions/s4/resume": st["resumed"] = True; return {}
        if path == "/assist/v1/code/sessions/s4/events":
            after = int(url.split("after=")[1].split("&")[0]) if "after=" in url else 0
            evs = [e for e in (S4_EVENTS + (S4_RESUMED if st["resumed"] else [])) if e["seq"] > after]
            return {"events": evs} if "wait=0" in url else sse(evs)
        return {}

    async with async_playwright() as p:
        br, ctx = await open_context(p, base, SCRIPT, handler)
        page = await ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.on("console", lambda m: st.__setitem__("done", True) if m.text == "FAKEWS_DONE" else None)
        await page.clock.install(time=CLOCK0)
        await page.clock.pause_at(CLOCK0 + timedelta(seconds=1))
        await page.goto(base + "/chat.html")
        await page.clock.run_for(2500)
        await page.wait_for_selector(".chat-input", timeout=8000)

        n = int(DUR / 1000 * fps); step = 1000 / fps; t = 0.0
        typed = 0; tt = 0; flags = set(); picked = 0
        async def once(name, cond, fn):
            if cond and name not in flags:
                flags.add(name); await fn()
        vis = lambda sel: page.locator(sel + ":visible").first.click(timeout=3000)
        for i in range(n):
            await once("menu", t >= 200, lambda: vis(".chat-menu"))
            await once("code", t >= 600, lambda: page.click('[data-nav="code"]'))
            await once("new-form", t >= 5000, lambda: page.click('[data-code-act="new"]'))
            await once("scroll", t >= 6200, lambda: page.evaluate("() => document.querySelector('textarea[name=task]').scrollIntoView({block: 'center'})"))
            if "scroll" in flags and tt < len(TASK):
                upto = min(len(TASK), int((t - 6400) / 1000 * 60) + 1) if t >= 6400 else 0
                if upto > tt:
                    if tt == 0: await page.click("textarea[name=task]")
                    await page.keyboard.type(TASK[tt:upto]); tt = upto
            await once("menu2", t >= ASK_AT - 200, lambda: vis(".chat-menu"))
            await once("new", t >= ASK_AT + 100, lambda: vis(".chat-new-pill--top"))
            if t >= ASK_AT + 400 and typed < len(PROMPT):
                upto = min(len(PROMPT), int((t - ASK_AT - 400) / 1000 * 70) + 1)
                if upto > typed:
                    if typed == 0: await page.click(".chat-input")
                    await page.keyboard.type(PROMPT[typed:upto]); typed = upto
            await once("send", typed >= len(PROMPT) and t >= ASK_AT + 1500, lambda: page.keyboard.press("Enter"))
            # the card: pick the first option of each page (plus a second one on the multi-choice page), then Next
            if st["done"] and t >= 10000 and "ask-end" not in flags:
                k = int((t - 10000) / 600)
                while picked <= k and picked < len(ASK["questions"]):
                    if await page.locator(".chat-ask").count():
                        await page.locator(".chat-ask-opt").first.click()
                        if picked == 0: await page.locator(".chat-ask-opt").nth(1).click()
                        if picked < len(ASK["questions"]) - 1: await page.click('[data-act="ask-next"]')
                        else: flags.add("ask-end")
                    picked += 1
            cap = [c for ms, c in CAPTIONS if ms <= t][-1]
            await page.evaluate(CAP_JS, cap)
            await page.screenshot(path=str(out / f"f{i:04d}.png"))
            await page.clock.run_for(int(round(step))); t += step
        (out / "errors.txt").write_text("\n".join(errs))
        print("frames", n, "errors", len(errs), "flags", sorted(flags), "done", st["done"], "picked", picked)
        await br.close()

asyncio.run(main())
