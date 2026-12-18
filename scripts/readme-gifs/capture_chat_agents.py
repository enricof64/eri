# SPDX-License-Identifier: MPL-2.0
"""Frames of the "ERI Chat calls sub-agents" demo. Runs INSIDE the browser-agent image, no network.
The REAL pages: the agent gallery and a turn in which ERI consults two specialist agents (chat.html, the consult cards the
page draws from `consult_agent` steps), then a Crew run (the Crew section of the dashboard, index.html, from /v1/crews). Synthetic data only (Alex, Sam, invented agents); the WebSocket is
scripted, the fake clock makes the capture repeatable. The caption strip at the top is added by this script.
Usage: capture_chat_agents.py REPO_DIR OUT_DIR [FPS]"""
import asyncio, sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from playwright.async_api import async_playwright
from demo_common import BASE_CONV, CAP_JS, T0, deltas, open_context, serve

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
fps = float(sys.argv[3]) if len(sys.argv) > 3 else 8
CLOCK0 = datetime.fromtimestamp(T0 / 1000, tz=timezone.utc)   # a datetime: a bare number is read as seconds by Playwright
DUR = 12500
CREW_AT = 8700           # from here the Crew section of the dashboard (a cut to another real page)

QUESTION = "Plan 3 days in Lisbon in May for Sam and me, within budget."
ANSWER = ("Done. **Travel Planner** found an evening flight and a hotel in Alfama (3 nights). "
          "**Budget Keeper** confirms about 1,150 EUR, inside your 1,400 EUR travel budget.")
CAPTIONS = [
    (0, "ERI Chat: a gallery of your own specialist agents"),
    (2000, "Ask something that needs more than one of them"),
    (3600, "ERI consults each specialist and shows its own tool calls"),
    (7000, "Then answers, with the results merged"),
    (CREW_AT, "Crews: a team of agents runs a goal step by step"),
]

def agent(i, name, desc, color, used=None):
    return {"id": i, "name": name, "description": desc, "color": color, "owner": "alex", "editable": True, "deletable": True,
            "shared": False, "hidden": False, "archived": False, "last_used_at": used, "last_conversation_id": None, "emoji": ""}
AGENTS = [
    agent("a1", "Travel Planner", "Flights, hotels and itineraries", "#6d8cff", T0 / 1000 - 3600),
    agent("a2", "Budget Keeper", "Tracks budgets and checks costs", "#3fb68b", T0 / 1000 - 7200),
    agent("a3", "Research Assistant", "Reads sources and writes cited summaries", "#e0a458"),
    agent("a4", "Meal Planner", "Weekly menus and shopping lists", "#d86a8a"),
    agent("a5", "Writing Coach", "Edits drafts and suggests clearer wording", "#9b7be0"),
]
OLD = [{**BASE_CONV, "id": "c-old1", "title": "Summary of the meeting notes", "updated_at": T0 / 1000 - 3600 * 5},
       {**BASE_CONV, "id": "c-old2", "title": "Birthday gift ideas for Sam", "updated_at": T0 / 1000 - 3600 * 27}]
def slot(i, agent_id, role): return {"id": i, "kind": "chat", "agent": agent_id, "role": role}
CREW = {"id": "cw1", "name": "Trip review crew", "description": "Plans a trip, checks the budget, then the lead merges one report",
        "autonomy": "semi_auto", "lead": {"kind": "chat", "agent": "a3", "role": "Merge the results into one short report"},
        "slots": [slot("planner", "a1", "Draft the itinerary"), slot("budget", "a2", "Check the cost against the budget")],
        "flow": {"type": "pipeline", "steps": ["planner", "budget"]}}
TRIP = {**BASE_CONV, "id": "c-trip", "title": "Lisbon trip", "updated_at": T0 / 1000, "created_at": T0 / 1000, "project_id": None}

def sub(name, args, status="ok", ms=None):
    return {"name": name, "args": args, "status": status, **({"ms": ms} if ms else {})}
def consult(i, agent_name, subs, status="running", ms=None):
    return {"id": i, "kind": "tool", "name": "consult_agent", "agent": agent_name, "status": status, "sub": subs,
            **({"ms": ms} if ms else {"at": "$NOW"})}

TP = [sub("search_flights", "Lisbon, 3 days in May", ms=900), sub("compare_hotels", "Alfama, 3 nights", ms=1100), sub("plan_itinerary", "museums, Sintra", ms=700)]
BK = [sub("search_memories", "travel budget", ms=420), sub("sum_expenses", "flights, hotel, food", ms=380)]
def st(at, step): return {"at": at, "ev": {"type": "step", "step": step}}
SCRIPT = [{"at": 100, "ev": {"type": "turn_started", "conversation_id": "c-trip"}},
          st(200, consult("s1", "Travel Planner", [])),
          st(500, consult("s1", "Travel Planner", [sub("search_flights", "Lisbon, 3 days in May", "running")])),
          st(800, consult("s1", "Travel Planner", [TP[0], sub("compare_hotels", "Alfama, 3 nights", "running")])),
          st(1100, consult("s1", "Travel Planner", TP[:2] + [sub("plan_itinerary", "museums, Sintra", "running")])),
          st(1400, consult("s1", "Travel Planner", TP, "ok", 1900)),
          st(1500, consult("s2", "Budget Keeper", [])),
          st(1800, consult("s2", "Budget Keeper", [sub("search_memories", "travel budget", "running")])),
          st(2100, consult("s2", "Budget Keeper", [BK[0], sub("sum_expenses", "flights, hotel, food", "running")])),
          st(2400, consult("s2", "Budget Keeper", BK, "ok", 1200))]
d, t_end = deltas(ANSWER, 2600, 80)
SCRIPT += d + [{"at": t_end + 100, "ev": {"type": "text_done", "text": ANSWER}},
               {"at": t_end + 200, "ev": {"type": "done", "conversation_id": "c-trip", "message_id": "m2", "timings": {"total": 9000}}}]
MESSAGES = [
    {"id": "m1", "seq": 1, "role": "user", "content": QUESTION, "created_at": T0 / 1000 - 8},
    {"id": "m2", "seq": 2, "role": "assistant", "content": ANSWER, "created_at": T0 / 1000, "timings": {"total": 9000},
     "steps": [consult("s1", "Travel Planner", TP, "ok", 2900), consult("s2", "Budget Keeper", BK, "ok", 1500)]}]
for s in MESSAGES[1]["steps"]: s.pop("at", None)


async def main():
    out.mkdir(parents=True, exist_ok=True)
    base = serve(repo)
    st_ = {"done": False}

    def handler(path, meth, body, url):
        if path == "/assist/v1/me": return {"user_id": "alex", "display_name": "Alex", "assistant_name": "ERI"}
        if path == "/assist/v1/history/projects": return {"results": []}
        if path == "/assist/v1/history/conversations" and meth == "POST": return {**TRIP, "title": ""}
        if path == "/assist/v1/history/conversations": return {"results": ([TRIP] if st_["done"] else []) + OLD, "next_before": None}
        if path == "/assist/v1/history/conversations/c-trip": return {"conversation": TRIP, "messages": MESSAGES, "has_more": False}
        if path == "/assist/v1/history/categories": return {"counts": {}}
        if path == "/assist/v1/agents": return {"results": AGENTS}
        if path == "/assist/v1/crews" and meth == "GET": return {"crews": [CREW]}
        if path == "/assist/v1/crews/modes": return {"modes": [{"id": a["id"], "name": a["name"], "runs_on": "chat"} for a in AGENTS]}
        if path.startswith("/assist/v1/crews/templates"): return {"templates": []}
        if path.endswith("/runs") and meth == "POST": st_["polls"] = 0; return {"job": "j1"}
        if path.startswith("/assist/v1/crews/runs/"):
            st_["polls"] = st_.get("polls", 0) + 1; k = st_["polls"]
            pl = {"state": "running", "steps": 2} if k <= 1 else {"state": "done", "steps": 4, "text": "Evening flight, hotel in Alfama (3 nights), a Sintra day trip."}
            bg = {"state": "waiting"} if k <= 1 else {"state": "running", "steps": 1} if k == 2 else {"state": "done", "steps": 3, "text": "About 1,150 EUR: inside the 1,400 EUR budget."}
            ld = {"state": "waiting"} if k <= 2 else {"state": "done", "steps": 2}
            fin = k >= 4
            return {"job": {"status": "done" if fin else "running", "result": "Lisbon, 3 days: flight, hotel in Alfama, Sintra day trip. About 1,150 EUR, inside the 1,400 EUR budget."},
                    "progress": {"slots": {"planner": pl, "budget": bg, "lead": ld}}}
        return {}

    async with async_playwright() as p:
        br, ctx = await open_context(p, base, SCRIPT, handler)
        page = await ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.on("console", lambda m: st_.__setitem__("done", True) if m.text == "FAKEWS_DONE" else None)
        await page.clock.install(time=CLOCK0)
        await page.clock.pause_at(CLOCK0 + timedelta(seconds=1))
        await page.goto(base + "/chat.html")
        await page.clock.run_for(2500)
        await page.wait_for_selector(".chat-input", timeout=8000)

        n = int(DUR / 1000 * fps); step = 1000 / fps; t = 0.0
        typed = 0; flags = set()
        async def once(name, cond, fn):
            if cond and name not in flags:
                flags.add(name); await fn()
        async def to_crews():
            await page.evaluate("try{localStorage.setItem('sb-user','owner');localStorage.setItem('sb-tab','crews')}catch(e){}")
            await page.goto(base + "/index.html")
            await page.clock.run_for(2000)
            await page.wait_for_selector("[data-crew-edit]", timeout=8000)
        async def run_crew():
            await page.fill("[data-goal]", "Plan 3 days in Lisbon in May, within budget")
            await page.click("[data-run]")
        scroll = "() => { const e = document.querySelector('#crew-run'); if (e) e.scrollIntoView({block: 'end'}); }"
        for i in range(n):
            await once("menu", t >= 200, lambda: page.locator(".chat-menu:visible").first.click(timeout=3000))
            await once("gallery", t >= 600, lambda: page.click('[data-nav="agents"]'))
            await once("menu2", t >= 1700, lambda: page.locator(".chat-menu:visible").first.click(timeout=3000))
            await once("new", t >= 2000, lambda: page.locator('.chat-new-pill--top:visible').first.click(timeout=3000))
            if t >= 2400 and typed < len(QUESTION):
                upto = min(len(QUESTION), int((t - 2400) / 1000 * 70) + 1)
                if upto > typed:
                    if typed == 0: await page.click(".chat-input")
                    await page.keyboard.type(QUESTION[typed:upto]); typed = upto
            await once("send", typed >= len(QUESTION) and t >= 3500, lambda: page.keyboard.press("Enter"))
            await once("fold", "send" in flags and t >= 4500, lambda: page.click(".chat-steps-fold summary"))
            await once("fold2", st_["done"] and t >= 7500 and t < CREW_AT, lambda: page.click(".chat-steps-fold summary"))
            await once("crews", t >= CREW_AT, to_crews)
            await once("edit", "crews" in flags and t >= CREW_AT + 700, lambda: page.click("[data-crew-edit]"))
            await once("run", "edit" in flags and t >= CREW_AT + 1300, run_crew)
            if "run" in flags: await page.evaluate(scroll)
            cap = [c for ms, c in CAPTIONS if ms <= t][-1]
            await page.evaluate(CAP_JS, cap)
            await page.screenshot(path=str(out / f"f{i:04d}.png"))
            dt = step * 3 if "run" in flags else step          # the crew run is shown as a time-lapse
            await page.clock.run_for(int(round(dt))); t += step
        (out / "errors.txt").write_text("\n".join(errs))
        print("frames", n, "errors", len(errs), "flags", sorted(flags), "done", st_["done"])
        await br.close()

asyncio.run(main())
