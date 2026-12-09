# Checking a crew's coding slot on the real ERI Code runner

The tests fake ERI Code's session. This runbook checks the real thing once, in a controlled session, without touching production data.
It needs about 30 minutes and an operator who may start a temporary container. **Nothing here restarts or changes a production service.**

## What can go wrong, and why it is a controlled session

- A coding slot opens a real ERI Code session on the runner: a worktree, the model, tool calls. In `classic` the session asks the person for
  approvals, which arrive as pushes on their phone.
- The runner and its token are shared with the production brain-assist, so use a **throwaway repository** and a **temporary second brain-assist**
  that only you use, then remove both.

## Steps

1. **Throwaway project.** Create a small git repository outside any real project, for example `<projects root>/_scratch/crew-check`, with one
   file and one commit (`git init`, `git add`, `git commit`). It must sit under the root the code runner can see (check its `PROJECTS_ROOT` mount;
   if the runner cannot see `_scratch`, put the folder inside that root under a name starting with `_crew-check-`).
2. **Register it as a project** in your own personal space (ERI Code → new project from a local folder), and note its project id (`pr_…`).
3. **A temporary brain-assist of the branch under test**, on another port and its own data folder, so that no production store is shared:
   - same image tag as production for the runner client settings, but the branch's code (build or run `uvicorn assist.main:app` from the checkout);
   - environment: `CREWS=1`, `CREWS_CODE_SLOTS=1`, `CREWS_STORE=<tmp>/crews.sqlite`, `CODE_STORE=<tmp>/code.sqlite`, `BG_STORE=<tmp>/bg.sqlite`,
     the same `CODE_RUNNER_URL` and `CODE_RUNNER_TOKEN` as production, and your own auth settings;
   - it must **not** run the schedulers or the proactive workers of production: leave `SCHEDULES_ENABLED` and the background workers off.
4. **A crew** (API or the Crew section): project = the throwaway project; default autonomy `full_auto`; members: one coding member `writer`
   (no override), one chat member `reviewer` set to `classic` (so the run stops for you). Confirm the automatic level once
   (`POST /v1/crews/{id}/confirm-auto`).
5. **Run it** with a tiny goal: «add a file hello.txt containing hello». Expected, in order:
   - `writer` goes `running`; an ERI Code session appears under the throwaway project; it commits to its own branch;
   - the run's `writer` output is the session's summary (files changed);
   - `reviewer` runs, then the run shows `awaiting_human` and you get a push «<crew>: <lead> needs your review»; approve it;
   - the lead's answer is the job's result.
6. **Then the negative checks:**
   - set the crew's default to `classic` and run again: `writer` must stop at the gate after its output;
   - change a member's role and run again: the run is refused with `crews.auto_confirm_needed` until you confirm again;
   - reject at the gate with a comment: the writer runs again with the comment (review loop) or the run stops (pipeline).
7. **Clean up:** stop and remove the temporary brain-assist and its data folder, delete the throwaway project and its worktree/branch from ERI Code
   (maintenance → clean), remove the `_scratch` folder, and check that production's session list shows nothing new.

## What to record

The time each step took, whether the push arrived, the session id of the coding session, and anything the faked tests would not have caught
(approval cards, a model timeout, the summary text). Put it in the PR that enables `CREWS_CODE_SLOTS` in production.
