## 949. Desktop screen, keyboard and mouse control on the Mac: background-first, person-always-wins, guide mode (2026-12-16, branch `docs/desktop-mac-control`)

**Design only, nothing implemented.** SPEC §673/§674/§680 built the policy core, the approvals, the kill switch and the action log of
computer use on the desktop app; today the only tool that runs is `computer.device_info`. This spec is the next layer, the tools that
act on the screen, keyboard and mouse of the Mac. Everything goes through the existing gate (`computer_policy`, approval text built from the
real arguments, rate cap, never-list, secure-field refusal, idle drop, action log, kill switch). Nothing here loosens it.

Ideas only, written from scratch; no code or text of any other project is used.

### 949.1 Modes (a per-request switch, default Guide; owner decisions of 2026-12-17 applied)
| Mode | Acts? | Pointer | Notes |
|---|---|---|---|
| Dry-run | no | untouched | plans, shows where it would act, posts nothing |
| Guide | no, never | untouched | points, labels, circles, draws an arrow; every acting command is refused in this mode |
| Background | yes | never moves | Accessibility first (press, focus, set value, insert text) on the target app; the person keeps working elsewhere |
| Drive | yes | moves | real mouse and keyboard; ships in the FIRST release (owner: without it the function is useless); Drive is an ordinary mode behind the autonomy level of §674, no separate opt-in |

Default is Guide. Background and Drive stay behind the existing autonomy levels of §674.

### 949.2 The person always wins
- In Drive and Dry-run, any real mouse or keyboard input pauses the current command and releases held keys and buttons.
- The stop shortcut is **double Esc**, in every mode, and nothing else is needed: it stops everything at once (the kill switch of §680 stays as the same stop path, not a second shortcut). In Background normal work does not interrupt.
- A pause never resumes by itself: the person resumes or cancels.

### 949.3 Tools (each declared in `CATALOG` with its own risk class, §673)
`computer.screen_look` (one frame), `computer.point` (guide marker), `computer.click`, `computer.type`, `computer.press`, `computer.scroll`,
`computer.drag`. Instant commands with no model call (scroll, next tab, press a key) use the same tools and the same gate.
- **Only the orb on screen**: the one thing ERI draws on the screen is the **ERI Orb v2**, which changes colour with the situation (idle, looking, acting, waiting for approval, paused, stopped; reusing the existing EriOrb v2 state table and colours, `ORB.md`; no new palette). No marker, arrow, circle or label is drawn. Guide mode therefore says in words (chat or voice) where to look and what to press.
- **Frames**: only changed frames are sent, downscaled, timestamped, multi-display aware; the person can exclude apps from capture by bundle id (empty by default).
- **Secrets**: a secure text field is never read or typed into (already §674); frames taken while an app on the person's own never-list is in front are dropped, not blurred.
- Typing into the app uses Accessibility value-set when the field supports it; otherwise key events to that app only. After a select-all-and-replace it checks the whole field was selected.

### 949.4 What leaves the Mac
Frames go to the model the person chose for the request (local model: nowhere else). The consent text shown at the first use says so in plain words; the egress rules of §945 apply to any text taken from the screen.

### 949.5 Slices (one branch, one PR for the whole function; slices are commits)
1. S1 pure core and tests: mode type, input-pause logic, frame-change gate, orb state machine (no OS calls; unit-tested on any OS).
2. S2 macOS adapters: Accessibility actions, event posting, capture (ScreenCaptureKit), permission checks and plain-words guidance.
3. S3 tools in `CATALOG` + approval texts + action-log fields.
4. S4 the ERI Orb v2 overlay (states and colours) and the settings switches, including the person's own never-list.
5. S5 verification on a real Mac with a small fixture app (type into a field, press a button, read it back through Accessibility, front app unchanged).

### 949.6 Not done on purpose
No Windows or Linux input backend in this spec; no unattended or scheduled control; no reading of password or secure fields; no control of the signing or deploy tooling of the same Mac (the person can add those apps to their own never-list on the machine that holds release keys); no voice control (a later spec).

### 949.7 Never-list
**Empty by default: no app is forbidden out of the box** (owner decision). The person can add apps (by bundle id) in settings; those apps are never acted on and never captured. The secure-text-field refusal of §674 is not an app list and stays. Every other gate in the header (approval, rate cap, idle drop, action log) is unchanged.

### 949.8 Decided by the owner (2026-12-17)
1. Drive mode (real mouse and keyboard) is in the first release.
2. Stop = double Esc, and nothing else to learn.
3. The only on-screen element is the ERI Orb v2, colour = situation.
4. No default never-list; the person adds their own.
