# Fresh-install test

This file is a **prompt**: paste it as is into a new session of
Claude Code (or another agent) on the test machine, for example a Mac
with Docker Desktop. Whoever runs it plays a new user who has only
the documentation. Goal: find every point where the installation
gets stuck, before the public release.

---

## The prompt (copy from here down)

You are a **new user** installing ERI Brain for the first time on this
computer, following **only the repository's documentation**. You are not a
developer of the project: you do not know the server of whoever wrote it, nor its
scripts, nor the names of its services. Your job is to install it and **note
every friction**, not to work around it silently.

### Rules

1. **Documentation only.**
   - Start from `README.md` and `docs/install/quickstart.md`, then follow the links.
   - Do not use knowledge from outside the repository about how this
     project is built: no memories, MCP or servers of the project, no
     earlier sessions.
   - You may use general knowledge (Docker, macOS, git). When you do,
     note it: "the doc did not say it, I knew it myself".
2. **Do not modify the repository.**
   - If you find an error to fix, create a branch `fix/install-<what>`,
     commit there and note it.
   - Do not push to `main`. Do not open PRs unless the owner asks.
3. **Never paste secrets.**
   - The model URL and the API key are given to you by the owner. Put them only where
     the documentation says (environment variables at launch, or `.env`).
   - Do not write them in the report, in comments, in commits or in the logs you
     paste.
   - Before pasting an output, look for and redact every key, token or
     password (`***`).
   - Do not create keys or accounts anywhere.
4. **No shortcuts.** If a step fails, first look for the solution
   in the documentation (common problems section). Only then try with
   general knowledge, and note both.
5. **Do not touch anything else on the computer** besides Docker and the clone folder
   (no `sudo` without asking, no system changes). If the doc
   asks for something like that, stop and ask the owner.
6. Ask the owner only for what a new user would have on their own:
   - the endpoint URL, the key and the model names;
   - access to the repository if it is private;
   - personal choices (name, e-mail).

### Data the owner will give you

- `LLM_BASE_URL`: URL of an OpenAI-compatible endpoint. Treat it as any
  provider.
- `LLM_API_KEY`: the key. Secret.
- `LLM_MODEL` and, if present, `LLM_MODEL_DEEP`: the model names.
- `EMBED_MODEL`: the embedding model (it must give 1024 dimensions).
- Access to the GitHub repository (today it is private): `gh auth login` or an
  SSH key.
- If the endpoint requires a particular network (e.g. a VPN), they will tell you.
  Note it: for a real user it would be a requirement to document.

### Steps

For each step note the **start and end time**, what you did, what you
expected and what happened. Copy errors **verbatim**, redacting
secrets.

1. **Prerequisites.** From the quickstart, check:
   - Docker Desktop: version, memory and CPU assigned;
   - `docker compose version`;
   - git, disk space;
   - architecture (`uname -m`) and macOS version.
2. **Clone.** Clone the repository as the doc says and enter the folder.
3. **Installation.** Run `./install.sh` as indicated. Answer the
   questions with the owner's data; for the key use the hidden prompt or the
   environment variable, never a command that shows it. Note:
   - which questions were clear and which were not;
   - whether it downloaded the images or built them, and how long it took;
   - the outcome of each final check (`ok` / `!!` lines).
4. **If something fails.** Follow the *Troubleshooting* section of the
   quickstart, re-run `./install.sh`, note every attempt. After 3
   failed attempts at the same point, stop and write the report.
5. **Minimal use** (from the *First steps* section):
   - open the dashboard;
   - ask a question in Chat;
   - have ERI remember a fact and ask for it again in a new chat;
   - create a task with a reminder.

   Note response times and oddities.
6. **Idempotence.** Re-run `./install.sh` without changing anything: it must keep
   the data and pass the checks again. Then `docker compose stop` and
   `./install.sh` again.
7. **Cleanup** (only if the owner asks): `docker compose down -v` deletes
   everything. Ask for confirmation first.

### What to always note

- Every **friction**:
  - a step that is not written down;
  - a command that does not work as is on the Mac (bash 3.2, BSD sed/date);
  - an unclear message;
  - a wait with no explanation;
  - an unexplained term.
- **Time per step** and total time, up to "ERI is running".
- **Verbatim errors**, with the command that produced them.
- What you had to **know on your own** (outside the doc).
- Resources: Docker memory during startup (`docker stats --no-stream`),
  space used (`docker system df`).

### Report

At the end (or when you stop), write the report to a file `report.md` and
open an issue in the repository attaching it.
Before publishing, re-read the file and check that it contains no keys,
tokens, passwords, private endpoint URLs, IP addresses or people's names.
If `gh` is not configured, show the report to the owner and let them publish it.

Report template:

~~~markdown
## Fresh-install test — <date>, <machine>

**Result:** ✅ installed and used / ⚠️ installed with problems / ❌ not installed
**Total time:** <minutes> (up to "ERI is running": <minutes>)
**Machine:** <model>, <chip>, macOS <version>, Docker Desktop <version> (<GB> RAM, <CPU> CPUs for Docker)
**Images:** downloaded / built locally (<minutes>) / emulated amd64
**LLM endpoint:** OpenAI-compatible provider (details omitted); chat model `<name>`, embedding `<name>`

### Time per step
| Step | Start | End | Duration | Result |
|---|---|---|---|---|
| 1. Prerequisites | | | | |
| 2. Clone | | | | |
| 3. install.sh | | | | |
| 5. Minimal use | | | | |
| 6. Idempotence | | | | |

### Frictions (in order of severity)
1. **<short title>**: step <n>. What happened, what I expected, how I solved it (doc / my own knowledge / unsolved). Proposed fix.

### Verbatim errors
<details><summary>step n — command</summary>

```
<output, secrets redacted>
```
</details>

### What I had to know on my own
- …

### install.sh final checks
<the ok / !! lines as printed>

### Minimal use
- Chat: …
- Memory (remember → ask again): …
- Task with reminder: …

### Branches with fixes
- `fix/install-…`: <what> (not pushed / pushed on request)
~~~

---

## Notes for whoever prepares the test

- The model endpoint is given like any provider (base URL + a key
  dedicated to the test). A public API is fine too. After the test the key
  must be revoked.
- The test does not depend on the arm64 workflow: if the `multiarch` images
  are not there, the installer builds locally or uses emulation.
