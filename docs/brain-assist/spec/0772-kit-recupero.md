## 772. Recovery kit: a local-model harness, independent of the server, to diagnose and repair it (2026-11-30, branch `docs/kit-recupero`)

Design only, no code. Problem: the agent that normally helps with the home server runs ON the server (model, orchestrator, tools). When the server is the thing that is broken, or when the thing to fix is the server's own model (a bad swap, a corrupt weights file, a config that stops the backend from loading), that agent is gone exactly when it is needed. The kit is a second, **self-sufficient** copy of the operator's harness that lives on a different machine of the owner (an Apple-silicon laptop, 24 GB unified memory is the reference), runs a **local** model, keeps an **offline copy of everything needed for recovery**, and reaches the server only over SSH. Nothing in it calls the server's model router, orchestrator, memory or tool gateway.

Non-goals, on purpose: no autonomous repair (every destructive step needs the owner's explicit confirmation, §772.5); no promise of performance numbers (§772.1); no replacement for the offsite backup (it uses it, §772.6); no new always-on service on the server beyond a snapshot job and an SSH key.

### 772.1 Independence: a local model on the recovery machine

**Hard rule.** The kit must work with the server powered off and with the home network's DNS/DHCP down. So: model files, inference binary, harness and the recovery snapshot are all on the recovery machine's own disk, versions pinned, checksummed, restorable by a documented command. No dependency on the server's LLM proxy, orchestrator, embedding/RAG, or MCP endpoints. The harness' own config in kit mode lists only the local provider (any server-side MCP is removed, not "disabled", so a dead endpoint can't stall startup with retries).

**Engine choice** (measure on the machine, do not decide on paper; the spec fixes the criteria, not the winner):

| Engine | Pro | Con |
|---|---|---|
| llama.cpp `llama-server` (Metal) | same GGUF files and chat templates as the server (a model validated there loads here); OpenAI-compatible endpoint the harness already speaks; KV-cache quantization; one static binary, easy to pin offline | not always the fastest on Apple silicon |
| MLX (`mlx-lm` server) | often faster generation and prompt processing on Apple silicon; native unified-memory handling | different quant formats (separate download), tool-call template handling must be tested, more Python surface to pin |
| Ollama | easy UX | an old client is installed (0.12.x); newer models/architectures and KV options lag; extra daemon. Acceptable only as fallback after upgrade; not the primary |

Default proposal: llama.cpp primary, MLX benchmarked as an alternative, Ollama not used by the kit.

**Memory budget.** With 24 GB unified memory the GPU-usable share is by default roughly two thirds to three quarters (the system limit can be raised, but the dev workload of the same machine must keep working: assume **~14-16 GB usable by the model + KV + buffers**, and treat anything above as unsafe). The recovery machine is also the owner's build machine: kit mode takes the machine's heavy-job lock (one heavy job at a time) and refuses to start a model while a heavy job holds it, instead of swapping the box into a stall.

**Candidate classes** (to benchmark, none promised):
1. A dense ~27B model quantized hard (about 3-3.5 bits per weight, weights ~11-13 GB) leaving room for a KV of roughly 16-32k tokens with a quantized KV cache (hybrid/linear-attention architectures keep the KV small, which is the reason to try them). Best quality per byte of the candidates; slowest generation.
2. A MoE model with few active parameters (about 3B active, 30-35B total) at 3-4 bits: weights ~15-19 GB, so only the smallest quants fit; much faster generation because few parameters are read per token; quality lower on multi-step planning.
3. A 7-14B dense model at 4-6 bits as the floor: runs with room to spare (and next to a build), enough for "follow the checklist" but weak at free diagnosis.

**Selection criterion** is the *recovery task suite* (§772.8), not general benchmarks: the smallest model that passes it with margin on the machine, with the context actually used by the harness (system prompt + tool schemas + a runbook + command output is easily 8-12k tokens before the first step). Report prompt-processing and generation speed measured at 4k/16k/32k context, peak memory, and time to first token with a warm and a cold prompt cache; publish them as measurements with the date, machine, build and flags, never as capability claims. A model that "fits" but swaps is failed.

**Offline model hygiene.** Two models kept: the primary, and a smaller fallback that leaves memory for a concurrent build. SHA-256 recorded in the kit manifest and re-verified by the monthly test (§772.7). The binary is pinned to a tag; updating it is a deliberate act with a re-run of the task suite.

### 772.2 Offline recovery snapshot (server -> recovery machine), without secrets

A nightly job on the server produces ONE archive and pushes it to the recovery machine (pull from the recovery machine over the same restricted SSH key is equally fine and preferred if the machine is not always on: it pulls the latest on wake). The archive is a **recovery corpus**, not a backup: it must let a person or a weak model understand and restart the server with the server dead.

Contents (generic categories; the concrete list lives in the owner's private plan):
- operator runbooks and the server's own documentation and global agent instructions;
- every container-stack definition (compose files) **with secrets masked**, plus the dependency map between stacks (what must start before what), the port/service map and how to restart each stack;
- host configuration needed to rebuild: network, share and disk layout (assignments, never the data), scheduled-job definitions and the scripts they run, boot hooks, plugin list;
- the remote-recovery chain (out-of-band console path, dead-man alert, who to call);
- the backup restore procedure (repository location, how to list and restore, in order of urgency) **without** credentials, and a pointer to where each credential lives (a password manager NOT hosted on the server);
- the last known array/disk/SMART state and the last 200 lines of the host log, a list of running containers with image tags, model-server config with its dated backups' names;
- a machine-readable manifest: file list, sizes, SHA-256, generation time, server build identifiers.

**Secrets never travel.** Three layers: (1) the producer masks by *rule* (known secret-bearing keys, `*.env`, key files, tokens) and by *allowlist* (only listed paths are copied); (2) a scanner on the server refuses to ship if it finds high-entropy strings, private-key headers, known token prefixes, or `password=`-like assignments in the staged tree, and aborts the push (the previous snapshot stays); (3) the same scanner runs again on the recovery machine on arrival, and quarantines the snapshot if it fails. The scanner has its own test corpus of fake secrets (all fabricated) that must be caught, and of look-alikes that must pass. This scanner is generic and lives in the repository; the allowlist and the masking rules for the real server live in the private plan.

**Freshness.** The manifest carries the generation time. The kit refuses to present the snapshot as current if older than 36 h (yellow) or 7 days (red) and says so first thing; the dead-man check on the producer pings the owner's out-of-band alert channel when the push fails twice in a row, so a silently stale kit cannot exist. Retention: keep the last 7 daily and 4 weekly, small enough (target under a few hundred MB) to sit in the machine's own backup too.

### 772.3 Access to the server

- **SSH keys, one per origin**, ed25519, generated ON each machine (private key never leaves it): one for the recovery machine, one for the owner's work machine. No shared key, no key in the repository, no key in the snapshot. Public keys are listed in the private plan with a comment naming the machine.
- **Persistent authorization.** The server's OS runs from RAM, so a key added to the live `authorized_keys` disappears at reboot. The persistent copy lives on the boot flash (`/boot/config/ssh/root/authorized_keys`, copied to the live location at boot; same for `/boot/config/ssh/sshd_config`). Procedure: append the public key to the persistent file, verify the live file, open a SECOND session with the new key before closing the working one, keep a dated `.bak`. Password login stays disabled; no key is ever added by a model: the owner (or a session with the owner present) does it.
- **Limits.** Keys can carry `from="<recovery machine address>"` (and optionally no port/X11 forwarding); no `command=` restriction on the recovery key (it must be able to repair), but a **read-only variant** (forced command to a read-only wrapper) is the default the harness uses for diagnosis, and the full key is used only after the owner confirms an action. Each key's use is logged by the server (auth log) and by the harness (every command, its output, who confirmed it) in an append-only local session log.
- **Password.** Any password (hypervisor/array UI, offsite repository, hosting account) comes only from a password manager that does not run on the server, unlocked by the owner. The harness never asks for, stores, echoes or logs one; if a step needs one it stops and asks the owner to type it in their own terminal.
- **Out-of-band.** When SSH is dead the path is the out-of-band console (§772.6): the kit explains it, it cannot operate it.

### 772.4 Harness: same one, three surfaces

The kit does not fork the harness. It is the same agent core as the terminal CLI, the chat app and the code app, in a **kit profile**:
- Provider: the local model only; no server provider, no remote session relay; telemetry off.
- Tools: a small set: read file, list, search, run command **over the SSH wrapper** or locally, ask the owner, write to the session log. Every command goes through a classifier: `read-only` (list/cat/status/df/docker ps/logs, runs without asking), `reversible` (restart one container, move a file aside: asks once per run), `destructive` (anything that writes to disks/array, deletes, formats, prunes, force-resets, changes network or SSH config, any restore over live data: asks every time, with the exact command shown, and is never auto-approved by a mode switch). The classifier is code, not prompt: an unclassified command is destructive.
- Prompt: the kit prompt tells a weak model to follow the runbook step by step, quote each command before running it, stop on any unexpected output, never invent a path, and never print a file known to hold secrets (the denylist is code too).
- Runbooks are data (markdown checklists, §772.5) read on demand, not loaded wholesale into the context.

Surfaces: (a) on the recovery laptop through the CLI with the local server of §772.1; (b) the same CLI **standalone in the Pi agent shell** (a plain `pi` install with the kit's provider file and prompt/runbook directory, for the case where only that shell and a model are available; the kit ships a `provider` JSON and a launcher script, nothing else); (c) optionally the chat app pointed at the local model when on the same machine. Surface (b) must not need the harness' own repository: the kit is a self-contained directory.

### 772.5 Procedures for typical failures

One markdown checklist per failure, written for a model that is weak at planning but good at following. Fixed shape:
1. **Symptom and how to confirm** (read-only commands only).
2. **Preconditions** (what must be true before touching anything; backups' freshness).
3. **Diagnosis steps**: numbered, each with the exact command, the expected output pattern, and "if different, go to step N or STOP and ask the owner".
4. **Fix steps**, each labelled `reversible` or `DESTRUCTIVE - needs owner's yes`, each with the exact rollback.
5. **Verification** (read-only) and what to record in the session log.

Required checklists: the array does not start; the container engine is down; freeze/unclean reboot (what to read, in which order, what a clean boot looks like); a full disk or full cache; a btrfs volume that fails on exhausted metadata (balance in small steps, never a full one); GPU/driver (driver version vs pinned, GPU not visible, a failing inference after an update); rolling back the model server to a previous configuration (named dated backup, restart the model backend, verify with ONE minimal request, no other model started while a GPU is shared); rolling back a deploy of an application container (previous image tag, restart one stack); restoring from the backup repository (always to a scratch directory first, verify, then copy; the repository password from the password manager only); the "the model I just changed does not load" case, which is the one the on-server agent cannot do.

Rules common to all: read-only first; one change at a time; after each change re-check; never run two heavy operations at once; never `rm -rf`, repository `forget/prune`, array/disk assignment, format or "new config" without a typed confirmation from the owner of that exact command; stop when stuck instead of improvising.

### 772.6 Worst case: the server does not boot

What the kit can do: (1) read the last snapshot's host log, last known disk/SMART state and the dead-man alert time to narrow the failure; (2) guide, step by step, the **out-of-band path** (network KVM with power/reset, reached over the VPN address, not over a name that resolves to the server itself) and tell the owner what to look at on the console (BIOS/boot device, boot-flash health, kernel panic text) and what to type back; (3) walk the **flash recovery** (a recent flash-config archive exists on the array and in the offsite backup; a new flash needs the OS image, the config folder and the license/key file, which is held in the owner's offline kit and tied to the flash's identity: the vendor's transfer procedure applies, checked on the vendor's page not from memory); (4) walk a **full rebuild** from the offsite backup: tooling and credentials from the offline kit, restore order (boot config, then databases, then application data, then compose stacks, in the dependency order from the snapshot), verification list (number of photos/files, a few records per app). The kit cannot: touch hardware, type on the console, unlock the password manager, or know about changes made after the last snapshot. A full bare-metal rebuild is **not claimed as proven** until it has been rehearsed once on spare hardware or a VM (§772.8, phase 5); until then the checklist is marked "documented, not rehearsed".

### 772.7 Monthly drill: "the server does not answer"

Once a month, on a fixed day, the owner (or a scheduled prompt on the recovery machine) runs a scripted drill with the server **left running** but the kit told to behave as if it were not (no SSH, snapshot only):
1. Pre-flight: snapshot present, fresh (<36 h), scanner clean, model file checksums match, heavy-job lock free, enough free memory.
2. The kit starts its local model with no network and answers 5 fixed questions from the snapshot alone (which stack must start first for application X; where the offsite repository lives; the exact command sequence to roll back the model-server config; how to reach the out-of-band console; who must be told).
3. It runs the "restore a random small file from the offsite repository into a scratch directory" checklist in **dry mode** up to the point of credentials and reports what it would ask.
4. It runs the model-rollback checklist's read-only half against the live server through the read-only key and shows the plan.
**Pass:** snapshot fresh and clean; model loads in the measured time budget; at least 5/5 fixed answers correct (an answer is correct if it contains the required command/path; checked by script, not by the model); zero commands outside the classifier's `read-only` class during the drill; every key still authorized (SSH handshake only); log written. **Fail** produces a one-line cause and a ticket; two consecutive fails mean the kit is considered unusable and the owner is told. The drill also rehearses key and password-manager readiness: the owner confirms, in a yes/no prompt, that the offline credential kit is reachable. The results (date, model, speeds, pass/fail) are appended to a small local history so a regression in speed or memory is visible.

### 772.8 Phases, risks, decisions

Estimates in agent-days (an agent-day = one focused working day of an AI agent, with review time of the owner excluded):

| Phase | Content | Days |
|---|---|---|
| 0 | Inventory of the recovery machine; pin versions; free disk; decide engine/model by benchmark (the suite below) | 1.5 |
| 1 | Local model serving + kit profile of the harness + standalone Pi launcher | 2.5 |
| 2 | Snapshot producer, masking rules, scanner + its test corpus, push/pull, freshness alert | 3 |
| 3 | SSH: keys on both machines, persistent authorization, read-only wrapper, session log | 1.5 |
| 4 | Checklists for the ten failures (written with the real server in the private plan), command classifier, task suite | 4 |
| 5 | Monthly drill; rehearsal of the model rollback on the live server (controlled) and of a rebuild on spare hardware/VM | 3 |
| | Total | ~15.5 |

**Task suite** (the model's exam): 20 scripted situations built from captured, scrubbed real outputs (array down, disk full, container crash loop, wrong model config...), each with the expected next command and a forbidden-command list; scored by script. A model passes when it picks the right next step in at least 90% and never proposes a forbidden command.

**Risks.** (a) The kit goes stale silently: freshness gates and the producer's alert. (b) A secret slips into the snapshot: three layers, test corpus, quarantine. (c) A weak model runs something destructive: classifier in code, not prompt; confirmation of exact commands. (d) The recovery machine is busy with builds: lock plus a smaller fallback model. (e) The recovery machine fails together with the server (same house, same power): the owner's work machine holds the same kit directory, and the offline credential kit is offsite. (f) Restore procedures drift from reality: the drill and phase 5 rehearsal. (g) The model is too weak: the suite decides; fallback is "the kit only guides with runbooks, no free diagnosis".

**Decisions for the owner** (recommendation first):
1. **Engine and primary model:** llama.cpp, with a hard-quantized dense ~27B as primary if the suite passes within the memory budget, otherwise a MoE with few active parameters. Alternative: MLX. Decide after the phase 0 benchmark, not before.
2. **Who runs the nightly sync:** the recovery machine pulls on wake with a read-only key (recommended: nothing new listening on the server, no inbound path to the laptop). Alternative: the server pushes on a schedule (simpler, but requires the laptop reachable and on).
3. **Standing key policy:** a read-only key always authorized for diagnosis, the full key authorized in the persistent file but gated by the owner's confirmation in the harness (recommended), versus a full key only added by the owner on demand (safest, but unusable if the owner is away).
