# Settings: second factor

Two blocks in the web dashboard, both small. The set-up itself happens on its own page, `/second-factor.html`
(see `docs/operate/second-factor.md` for the full design, recovery and break-glass).

**Everyone: Settings, Profile, block "Second factor".** One line says where you stand: off, started, on (with the recovery codes left),
already covered by your sign-in provider, or required by your administrator (with a note when you are still in the grace period).
The button opens the set-up page: **Set up**, **Finish setup** or **Manage**. Nothing secret is ever shown in Settings.

**Administrators: Settings, People, block "Second factor: who must have it".** Choose who must have a second factor (nobody,
administrators, everyone) and the grace period in days (0 to 90). Rules the server enforces and the page explains:

- Turning it on needs your **own** second factor, set up and verified a moment ago, so the rule cannot lock you out. If it
  refuses, the page shows a **Verify now** link to the set-up page; verify there, come back and save again.
- Turning it off needs a recent verification as well.
- If the server's own configuration fixes the mode, the form is read-only and says so.
- A lost device is still handled with `POST /v1/admin/auth/2fa/<user>/disable` or the host command in the operate guide.
