## 130. One list of projects, whatever their space (2026-10-29, branch `feat/spaces-one-list`)

**Problem.** ERI Work (`progetti.js`) listed only the projects of work spaces, so a project in the personal
space appeared in no «Progetti» list; ERI Chat split its panel into «Progetti di lavoro» and «Cartelle
mie», keeping «lavoro» in the navigation and putting a personal folder linked to a Brain project among the
plain folders.

**Web (ERI Work «Progetti»).** The list also loads the projects of the personal space (no tickets are
asked for it: `tickets.work_only`); a failure there leaves the work projects shown. The space label stays
on only with two or more contributing spaces (§95.10); a personal project reads «Personale». A personal
project's page opens in place, without switching the dashboard's space, and its work-only parts do not call
work endpoints: the hub-based cards (decisions, activity, PRs/CI, sessions, chat list), architecture and
tracker are empty or say «Disponibile solo per i progetti negli spazi di progetto»; the Ticket tab says
«Ticket: sposta il progetto in «<spazio>» per usarli.» with «Sposta in…» (the move dialog of §57), the
suggested space being the projects space (§126) when it is a work space, else the first work space (none:
a plain notice). Members, links and folders keep working (mem0-api serves the personal space too).

**ERI Chat «Progetti».** One section «Progetti» holds every folder with a Brain project behind it
(`brain_project_id` set, managed or not, any space), then «Cartelle» (folders without a project, system
folders last). A personal project's row still opens as a folder (its chats); its space label (with 2+
spaces) reads «Personale». Owner-approved renames, same functions:

| Key | Before | After |
|---|---|---|
| `projects_section_work` | Progetti di lavoro | Progetti |
| `projects_section_mine` | Cartelle mie | Cartelle |
| `convert_to_work_project`, `convert_dialog_title` | Trasforma in progetto ERI Work | Rendi progetto |

Nothing is removed and no data changes.

Code: `mem0-dashboard/js/tabs/progetti.js`, `js/work/model.js` (`isPersonalSid`, `ticketsNotice`),
`js/work/api.js` (`defaultProjectsSpace`), Android `app-chat` `WorkProjectModel.kt` (`split`), `ChatHome.kt`,
strings. Tests: `mem0-dashboard/tests/work.test.mjs`, Android `WorkProjectModelTest`.

