// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.CodeForkCleanup
import io.github.enricof64.eri.shared.history.CodeForkList
import io.github.enricof64.eri.shared.history.ForkGraph
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.WorkApi
import io.github.enricof64.eri.shared.spaces.SpaceMember
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.work.ActivityItem
import io.github.enricof64.eri.shared.work.EriStatus
import io.github.enricof64.eri.shared.work.FolderBrowse
import io.github.enricof64.eri.shared.work.HeldComment
import io.github.enricof64.eri.shared.work.LinkCheck
import io.github.enricof64.eri.shared.work.MyWork
import io.github.enricof64.eri.shared.work.ProjectActivity
import io.github.enricof64.eri.shared.work.ProjectCode
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.ProjectLink
import io.github.enricof64.eri.shared.work.ProjectStatus
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.TicketDraft
import io.github.enricof64.eri.shared.work.TicketAttachment
import io.github.enricof64.eri.shared.work.TrackerStatus
import io.github.enricof64.eri.shared.work.WebhookStatus
import io.github.enricof64.eri.shared.work.WorkProjectRules
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.shared.work.WorkflowStatus
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** A file chosen on the phone, read and ready to send (SPEC §84). */
class PickedFile(val name: String, val mime: String, val bytes: ByteArray) {
    val size: Long get() = bytes.size.toLong()
}

/** One part of the screen: loading, its data, or why it is missing (each part fails alone). */
data class Part<T>(val data: T? = null, val loading: Boolean = false, val error: Throwable? = null)

/** A start of ERI refused by `board.blocked_by`: what to repeat if the person insists (SPEC §778.4). */
data class BlockedStart(val ref: String, val plan: Boolean, val done: String, val message: String)

/** Per project: the hub (SPEC §61.3), and its tracker / webhook state for «Altro». */
data class WorkUi(
    /** «Nuovo progetto» with code (SPEC §112): repo / fork / local folder + the project. */
    val newProject: io.github.enricof64.eri.shared.history.NewProjectUi? = null,
    val myWork: Part<MyWork> = Part(),
    val projects: Part<List<SpaceProject>> = Part(),
    /** Open tickets of the whole space (the Ticket tab's «Tutti i progetti» and the board). */
    val allOpen: Part<List<Ticket>> = Part(),
    val mine: Part<List<Ticket>> = Part(),
    val hubs: Map<String, Part<ProjectHub>> = emptyMap(),
    /** «Codice» per project, also behind the list's PR/CI chip (cached 120 s on the server). */
    val code: Map<String, ProjectCode> = emptyMap(),
    /** SPEC §86: the local forks of each project's repo («Fork» in «Codice»). */
    val forks: Map<String, Part<CodeForkList>> = emptyMap(),
    /** SPEC §86: the last cleanup of each project (what was removed / kept). */
    val forksDone: Map<String, CodeForkCleanup> = emptyMap(),
    val forksBusy: Set<String> = emptySet(),
    /** SPEC §87: the fork graph per project, shown when the project is in [graphOpen]; the states drawn. */
    val graphs: Map<String, Part<ForkGraph>> = emptyMap(),
    val graphOpen: Set<String> = emptySet(),
    val graphInclude: Set<String> = setOf("active", "abandoned"),
    val projectTickets: Map<String, Part<List<Ticket>>> = emptyMap(),
    val ticket: Part<Ticket> = Part(),
    /** SPEC §85: may ERI work on the open ticket, its session, the PR to suggest (null = unknown / older server). */
    val eri: EriStatus? = null,
    /** An ERI action is on its way (the buttons wait). */
    val eriBusy: Boolean = false,
    /** SPEC §778.4: the start refused because a blocker is open; the sheet asks «Avvia comunque?». */
    val blockedStart: BlockedStart? = null,
    val workflows: Map<String, List<WorkflowStatus>> = emptyMap(),
    val members: List<SpaceMember> = emptyList(),
    val held: List<HeldComment> = emptyList(),
    val trackers: Map<String, TrackerStatus> = emptyMap(),
    val webhooks: Map<String, WebhookStatus> = emptyMap(),
    val folders: Map<String, LinkCheck> = emptyMap(),
    val spaceIntegrations: Integrations? = null,
    val spaceAgents: List<ChatAgent>? = null,
    /** Folder browser state per project/kind: key is "$pid/$kind". */
    val folderBrowse: Map<String, Part<FolderBrowse>> = emptyMap(),
    val connections: List<CodeForgeConnection>? = null,
    /** Architecture diagrams per project (server decides availability and fallback reason). */
    val architecture: Map<String, Part<io.github.enricof64.eri.shared.work.ArchitectureView>> = emptyMap(),
    /** HTML diagram per project (loaded separately based on dark/lang, cached). */
    val architectureHtml: Map<String, Part<String>> = emptyMap(),
    /** ERI Code sessions whose «Mergia» is in flight (their button waits). */
    val merging: Set<String> = emptySet(),
    /** SPEC §105: project status per project. */
    val status: Map<String, Part<ProjectStatus>> = emptyMap(),
    /** SPEC §105: project activity per project; items accumulated across pages, `next` from last page. */
    val activity: Map<String, Part<ProjectActivity>> = emptyMap(),
    /** SPEC §105: goals per project. */
    val goals: Map<String, Part<io.github.enricof64.eri.shared.work.GoalList>> = emptyMap(),
    /** SPEC §105: routines per project. */
    val routines: Map<String, Part<io.github.enricof64.eri.shared.work.RoutineList>> = emptyMap(),
    /** SPEC §105: budget per project. */
    val budget: Map<String, Part<io.github.enricof64.eri.shared.work.BudgetView>> = emptyMap(),
    /** A one-shot message (saved, refused…), already in words. */
    val message: String? = null,
    /** Set after a successful save: the sheet closes. */
    val saved: Long = 0,
    /** Files being sent to the open ticket (the sheet shows a progress row). */
    val uploading: Int = 0,
    /** SPEC §131, merged lists only: project id, ticket id/key, held comment id → its space ([WorkMerge]). */
    val spaceOf: Map<String, String> = emptyMap(),
)

/**
 * The Lavoro shell of ONE work space (SPEC §77). Everything goes through
 * [WorkApi] as the person; nothing here is cached on disk (the data is the
 * space's, the device may be shared between profiles).
 */
class WorkViewModel(private val app: BrainServices, val spaceId: String) : ViewModel() {
    private val _state = MutableStateFlow(WorkUi())
    val state: StateFlow<WorkUi> = _state.asStateFlow()

    /** Test hook (the parity shots): shows [ui] as the state, whatever the server said. */
    fun preview(ui: WorkUi) { _state.value = ui }

    /** Turns an error into words (set by the screen: strings live in resources). */
    var describe: (Throwable) -> String = { it.message ?: "Errore" }

    /** The active profile on this device (ticket #46: drafts are kept per profile). */
    val profileId: String get() = app.profiles.state.value.active?.id ?: "default"

    private suspend fun api(): WorkApi = app.repository.workApi(spaceId)

    /** The project home's «Tasks» section: my own tasks filed under the project, through ERI Task's routes (the person's profile, not the space's). */
    val projectTasks: io.github.enricof64.eri.tasks.ui.ProjectTasksRemote by lazy {
        io.github.enricof64.eri.tasks.ui.ApiProjectTasksRemote {
            app.repository.let { r -> r.clientFor(r.profiles.state.value.active?.id.orEmpty(), { u, t, h -> io.github.enricof64.eri.tasks.data.TasksApi(u, t, h) }) }
        }
    }

    /** SPEC §147: the profile's ERI Code API, for the project's read-only «File» tab. */
    suspend fun codeApi(): io.github.enricof64.eri.shared.net.CodeApi = app.repository.code()

    private fun launchSafe(onError: (Throwable) -> Unit = { e -> say(e) }, block: suspend () -> Unit) {
        viewModelScope.launch {
            try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) { onError(e) }
        }
    }

    private fun say(e: Throwable) = _state.update { it.copy(message = describe(e)) }

    fun consumeMessage() = _state.update { it.copy(message = null) }

    /** A message already in words (e.g. «ERI Chat is not installed»). */
    fun tell(text: String) = _state.update { it.copy(message = text) }

    /** A new project of the space (SPEC §51.2; owners/admins), then its page. */
    fun createProject(name: String, then: (String) -> Unit) = launchSafe {
        val p = app.repository.spacesApi().createProject(spaceId, name)
        refreshProjects()
        then(p.id)
    }

    // ── «Nuovo progetto» with code (SPEC §112) ───────────────────────────────
    // The owner's ERI Code API (personal context) with this space in the body: the
    // space's forge connections only, never a member's own token.

    private var newProjectJob: kotlinx.coroutines.Job? = null
    /** How often a pending creation is read again (tests set 0). */
    var newProjectPollMs: Long = 2_000L

    fun openNewProject(kind: io.github.enricof64.eri.shared.history.NewProjectKind, name: String = "") {
        val form = io.github.enricof64.eri.shared.history.NewProjectForm(kind = kind, name = name, spaceId = spaceId)
        _state.update { it.copy(newProject = io.github.enricof64.eri.shared.history.NewProjectUi(form = form)) }
        launchSafe({ /* no connections: the form says a connection is needed */ }) {
            val conns = app.repository.code().connections(spaceId)
            _state.update { s -> s.copy(newProject = s.newProject?.let { np ->
                np.copy(connections = conns, form = if (np.form.connectionId == null && conns.isNotEmpty())
                    np.form.copy(connectionId = conns.first().id) else np.form)
            }) }
        }
    }

    fun editNewProject(f: (io.github.enricof64.eri.shared.history.NewProjectForm) -> io.github.enricof64.eri.shared.history.NewProjectForm) =
        _state.update { s -> s.copy(newProject = s.newProject?.let { it.copy(form = f(it.form).copy(spaceId = spaceId), formError = null) }) }

    fun submitNewProject() {
        val np = _state.value.newProject ?: return
        io.github.enricof64.eri.shared.history.NewProjectFormLogic.validate(np.form)?.let { err ->
            _state.update { it.copy(newProject = np.copy(formError = err)) }
            return
        }
        val req = io.github.enricof64.eri.shared.history.NewProjectFormLogic.toRequest(np.form).copy(openSession = false)
        _state.update { it.copy(newProject = np.copy(phase = io.github.enricof64.eri.shared.history.NewProjectPhase.SUBMITTING,
            error = null, approval = null)) }
        newProjectJob?.cancel()
        newProjectJob = viewModelScope.launch {
            try {
                val code = app.repository.code()
                val end = io.github.enricof64.eri.shared.net.NewProjectRunner(code::newProject, code::newProjectStatus,
                    pollMs = newProjectPollMs).run(req) { r -> _state.update { s -> s.copy(newProject = s.newProject?.with(r)) } }
                if (end.status == "done") refreshProjects()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> s.copy(newProject = s.newProject?.copy(
                    phase = io.github.enricof64.eri.shared.history.NewProjectPhase.ERROR, error = describe(e))) }
            }
        }
    }

    fun decideNewProjectApproval(approve: Boolean) {
        val np = _state.value.newProject ?: return
        val card = np.approval ?: return
        val nonce = card.nonce ?: return
        _state.update { it.copy(newProject = np.copy(deciding = true)) }
        launchSafe({ e -> _state.update { s -> s.copy(newProject = s.newProject?.copy(deciding = false, error = describe(e))) } }) {
            app.repository.code().decideApproval(card.id, if (approve) "approve" else "deny", nonce)
            _state.update { s -> s.copy(newProject = s.newProject?.let {
                it.copy(deciding = false, approval = it.approval?.copy(status = if (approve) "approved" else "denied"))
            }) }
        }
    }

    fun closeNewProject() {
        newProjectJob?.cancel()
        newProjectJob = null
        _state.update { it.copy(newProject = null) }
    }

    // ── Oggi ─────────────────────────────────────────────────────────────────
    fun refreshToday() {
        _state.update { it.copy(myWork = it.myWork.copy(loading = true, error = null)) }
        launchSafe({ e -> _state.update { it.copy(myWork = Part(error = e)) } }) {
            val w = api().myWork()
            _state.update { it.copy(myWork = Part(w)) }
        }
        loadHeld()
        refreshProjects()
    }

    fun loadHeld() = launchSafe({ /* older server or no right: the card stays hidden */ }) {
        val h = api().held().held
        _state.update { it.copy(held = h) }
    }

    fun publish(commentId: String, done: String) = launchSafe {
        api().publish(commentId)
        _state.update { st -> st.copy(held = st.held.filterNot { it.commentId == commentId }, message = done) }
    }

    // ── Progetti ─────────────────────────────────────────────────────────────
    fun refreshProjects() {
        _state.update { it.copy(projects = it.projects.copy(loading = true, error = null)) }
        launchSafe({ e -> _state.update { it.copy(projects = Part(it.projects.data, error = e)) } }) {
            val ps = app.repository.spacesApi().projects(spaceId).filter { it.status != "archived" }
            _state.update { it.copy(projects = Part(ps)) }
            refreshAllOpen()
            // the PR/CI chip of the list: a few projects with a repo, each alone
            coroutineScope {
                ps.filter { it.hasRepo }.take(MAX_CODE_CHIPS).map { p ->
                    async {
                        runCatching { api().code(p.id) }.getOrNull()?.let { c -> _state.update { it.copy(code = it.code + (p.id to c)) } }
                    }
                }.awaitAll()
            }
        }
    }

    fun refreshAllOpen() {
        _state.update { it.copy(allOpen = it.allOpen.copy(loading = true, error = null), mine = it.mine.copy(loading = true, error = null)) }
        launchSafe({ e -> _state.update { it.copy(allOpen = Part(it.allOpen.data, error = e), mine = Part(it.mine.data, error = e)) } }) {
            val a = api()
            val all = a.tickets(open = true, limit = 200).tickets
            val mine = a.tickets(assignee = "me", open = true, limit = 200).tickets
            _state.update { it.copy(allOpen = Part(all), mine = Part(mine)) }
        }
    }

    fun openProject(pid: String) {
        _state.update { it.copy(hubs = it.hubs + (pid to (it.hubs[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(hubs = it.hubs + (pid to Part(it.hubs[pid]?.data, error = e))) } }) {
            val h = api().hub(pid)
            _state.update { st ->
                st.copy(hubs = st.hubs + (pid to Part(h)), code = h.sections.code?.let { st.code + (pid to it) } ?: st.code)
            }
            loadFolders(pid, h.project.links)
        }
        loadProjectTickets(pid)
        loadWorkflow(pid)
        loadMembers()
    }

    fun loadProjectTickets(pid: String) {
        _state.update { it.copy(projectTickets = it.projectTickets + (pid to (it.projectTickets[pid] ?: Part()).copy(loading = true))) }
        launchSafe({ e -> _state.update { it.copy(projectTickets = it.projectTickets + (pid to Part(error = e))) } }) {
            val t = api().tickets(project = pid, open = true, limit = 200).tickets
            _state.update { it.copy(projectTickets = it.projectTickets + (pid to Part(t))) }
        }
    }

    /** SPEC §86: the project's local forks (code permission; the error stays in the card). */
    fun loadForks(pid: String) {
        _state.update { it.copy(forks = it.forks + (pid to (it.forks[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(forks = it.forks + (pid to Part(it.forks[pid]?.data, error = e))) } }) {
            val d = api().forks(pid)
            _state.update { it.copy(forks = it.forks + (pid to Part(d))) }
        }
    }

    /** SPEC §87: show or hide the fork graph of [pid] (loaded when shown). */
    fun toggleGraph(pid: String) {
        val open = pid !in _state.value.graphOpen
        _state.update { it.copy(graphOpen = if (open) it.graphOpen + pid else it.graphOpen - pid) }
        if (open) loadGraph(pid)
    }

    /** SPEC §87: draw or hide one state (`active` | `merged` | `abandoned`); one at least stays. */
    fun toggleGraphState(pid: String, state: String) {
        val cur = _state.value.graphInclude
        val next = if (state in cur) cur - state else cur + state
        if (next.isEmpty()) return
        _state.update { it.copy(graphInclude = next) }
        loadGraph(pid)
    }

    fun loadGraph(pid: String) {
        _state.update { it.copy(graphs = it.graphs + (pid to (it.graphs[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(graphs = it.graphs + (pid to Part(it.graphs[pid]?.data, error = e))) } }) {
            val order = listOf("active", "merged", "abandoned")
            val g = api().forksGraph(pid, order.filter { it in _state.value.graphInclude })
            _state.update { it.copy(graphs = it.graphs + (pid to Part(g))) }
        }
    }

    /** SPEC §86: «Pulisci» ([fork]) or «Pulisci i fork uniti» (null); the server keeps every safety rule. */
    fun cleanForks(pid: String, fork: String?) {
        if (pid in _state.value.forksBusy) return
        _state.update { it.copy(forksBusy = it.forksBusy + pid) }
        viewModelScope.launch {
            try {
                val r = api().cleanForks(pid, listOfNotNull(fork))
                _state.update { it.copy(forksDone = it.forksDone + (pid to r)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                say(e)
            }
            _state.update { it.copy(forksBusy = it.forksBusy - pid) }
            loadForks(pid)
            if (pid in _state.value.graphOpen) loadGraph(pid)
        }
    }

    fun refreshCode(pid: String) = launchSafe {
        val c = api().code(pid)
        _state.update { it.copy(code = it.code + (pid to c)) }
    }

    private suspend fun loadFolders(pid: String, links: List<ProjectLink>) {
        for (kind in listOf("note_folder", "nextcloud_folder")) {
            val ref = WorkRules.folder(links, kind) ?: continue
            val c = runCatching { api().checkLink(pid, kind, ref) }.getOrNull() ?: continue
            _state.update { it.copy(folders = it.folders + ("$pid/$kind" to c)) }
        }
    }

    /** Links a folder of the space's Nextcloud to the project (checked first, SPEC §62). */
    fun linkFolder(pid: String, kind: String, ref: String, notConfigured: String) = launchSafe {
        val a = api()
        val c = a.checkLink(pid, kind, ref)
        if (!c.ok) {
            _state.update { it.copy(message = if (c.reason == "not_configured") notConfigured else (c.reason ?: "?"), folders = it.folders + ("$pid/$kind" to c)) }
            return@launchSafe
        }
        a.addLink(pid, kind, c.ref ?: ref)
        openProject(pid)
    }

    /** Browses folders for linking (folder picker, SPEC §62). */
    fun browseFolder(pid: String, kind: String, path: String) = launchSafe({ e ->
        _state.update { it.copy(folderBrowse = it.folderBrowse + ("$pid/$kind" to Part(error = e))) }
    }) {
        val key = "$pid/$kind"
        _state.update { it.copy(folderBrowse = it.folderBrowse + (key to (it.folderBrowse[key] ?: Part()).copy(loading = true, error = null))) }
        val result = api().browseLinks(pid, kind, path)
        _state.update { it.copy(folderBrowse = it.folderBrowse + (key to Part(result))) }
    }

    fun loadWorkflow(pid: String) = launchSafe({ }) {
        if (pid in _state.value.workflows) return@launchSafe
        val w = WorkRules.workflow(api().workflow(pid))
        _state.update { it.copy(workflows = it.workflows + (pid to w)) }
    }

    fun loadMembers() = launchSafe({ }) {
        if (_state.value.members.isNotEmpty()) return@launchSafe
        val m = app.repository.spacesApi().members(spaceId).members
        _state.update { it.copy(members = m) }
    }

    fun loadStatus(pid: String) {
        _state.update { it.copy(status = it.status + (pid to (it.status[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(status = it.status + (pid to Part(it.status[pid]?.data, error = e))) } }) {
            val s = api().projectStatus(pid)
            _state.update { it.copy(status = it.status + (pid to Part(s))) }
            // the server is writing a new status in the background: fetch it once more
            if (s.refreshing) {
                kotlinx.coroutines.delay(20_000)
                val fresh = api().projectStatus(pid)
                _state.update { it.copy(status = it.status + (pid to Part(fresh))) }
            }
        }
    }

    fun refreshStatus(pid: String) {
        _state.update { it.copy(status = it.status + (pid to (it.status[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(status = it.status + (pid to Part(it.status[pid]?.data, error = e))) } }) {
            val s = api().refreshProjectStatus(pid)
            _state.update { it.copy(status = it.status + (pid to Part(s))) }
        }
    }

    fun loadActivity(pid: String, more: Boolean = false) {
        val key = pid
        val before = if (more) _state.value.activity[key]?.data?.next else null
        _state.update { it.copy(activity = it.activity + (key to (it.activity[key] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(activity = it.activity + (key to Part(it.activity[key]?.data, error = e))) } }) {
            val a = api().projectActivity(pid, before = before)
            _state.update { st ->
                val oldActivity = st.activity[key]?.data
                val merged = if (more && oldActivity != null) {
                    // Merge old items with new ones, accumulating
                    val mergedItems = WorkProjectRules.mergeActivity(oldActivity.items, a.items)
                    a.copy(items = mergedItems)
                } else {
                    a
                }
                st.copy(activity = st.activity + (key to Part(merged)))
            }
        }
    }

    /** «Architettura» (SPEC §98): the view, then — when there is a diagram — the viewer page in this look. */
    fun loadArchitecture(pid: String, dark: Boolean, lang: String) {
        _state.update { it.copy(architecture = it.architecture + (pid to (it.architecture[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(architecture = it.architecture + (pid to Part(it.architecture[pid]?.data, error = e))) } }) {
            val view = api().architecture(pid)
            _state.update { it.copy(architecture = it.architecture + (pid to Part(view))) }
            if (view.available) {
                launchSafe({ e -> _state.update { it.copy(architectureHtml = it.architectureHtml + (pid to Part(it.architectureHtml[pid]?.data, error = e))) } }) {
                    val html = api().architectureHtml(pid, dark = dark, lang = lang)
                    _state.update { it.copy(architectureHtml = it.architectureHtml + (pid to Part(html))) }
                }
            }
        }
    }

    /** «Mergia» of a PR opened by an ERI Code session: the server asks for the approval on the phone. */
    fun merge(pid: String, sessionId: String, sent: String) {
        if (sessionId in _state.value.merging) return
        _state.update { it.copy(merging = it.merging + sessionId) }
        launchSafe({ e -> _state.update { it.copy(merging = it.merging - sessionId) }; say(e) }) {
            api().mergeSession(sessionId)
            _state.update { it.copy(merging = it.merging - sessionId, message = sent) }
            openProject(pid)
        }
    }

    // ── tickets ──────────────────────────────────────────────────────────────
    fun openTicket(ref: String) {
        _state.update { it.copy(ticket = Part(loading = true)) }
        launchSafe({ e -> _state.update { it.copy(ticket = Part(error = e)) } }) {
            val t = api().ticket(ref)
            _state.update { it.copy(ticket = Part(t), eri = null) }
            t.project?.id?.let { loadWorkflow(it) }
            loadMembers()
            loadEri(t.id.ifBlank { ref })
        }
    }

    /** Closes the «Avvia comunque» question without starting (SPEC §778.4). */
    fun dismissBlockedStart() = _state.update { it.copy(blockedStart = null) }

    /** The deliberate second tap: start although a blocker is open. */
    fun startAnyway() {
        val b = _state.value.blockedStart ?: return
        _state.update { it.copy(blockedStart = null) }
        startEri(b.ref, b.plan, b.done, force = true)
    }

    fun closeTicket() = _state.update { it.copy(ticket = Part(), eri = null) }

    // ── ERI on the ticket (SPEC §85) ─────────────────────────────────────────
    /** What the sheet shows about ERI; an older server (404) leaves it hidden. */
    fun loadEri(ref: String) = launchSafe({ _state.update { it.copy(eri = null) } }) {
        val e = api().eri(ref)
        _state.update { it.copy(eri = e) }
    }

    /** The board of project [pid] as [io.github.enricof64.eri.kanban.BoardSource] (SPEC §778): JSON in, contract out. */
    fun boardSource(pid: String): io.github.enricof64.eri.kanban.BoardSource = object : io.github.enricof64.eri.kanban.BoardSource {
        private suspend fun <T> mapped(block: suspend () -> T): T = try { block() } catch (e: BrainApiException) {
            throw when {
                e.status == 503 || e.status == 404 || e.status == 405 -> io.github.enricof64.eri.kanban.BoardUnavailable(e.message ?: "")
                e.status == 409 || e.code == "board.rank" -> io.github.enricof64.eri.kanban.BoardConflict(e.message ?: "")
                else -> e
            }
        }
        override suspend fun board(since: String?, assignee: String?, query: String?) = mapped {
            api().boardJson(pid, since, assignee, query)
        }.let { io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(io.github.enricof64.eri.kanban.Board.serializer(), it) }
        override suspend fun move(cardId: String, status: String, before: String?, version: Int?) = mapped {
            api().moveJson(cardId, status, before, version)
        }.let { io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(io.github.enricof64.eri.kanban.MoveResult.serializer(), it) }
        override suspend fun create(title: String, status: String) {
            api().create(pid, TicketDraft(title = title, status = status), kotlin.uuid.Uuid.random().toString())
        }
    }

    /** «Prepara un piano» ([plan]) or «Fai lavorare ERI»; [then] gets the session to open. */
    fun startEri(ref: String, plan: Boolean, done: String, force: Boolean = false) = eriAction(ref, onError = { e ->
        // SPEC §778.4: an open blocker asks for a deliberate second tap («Avvia comunque»), never starts by itself
        if (e is BrainApiException && e.code == "board.blocked_by") {
            _state.update { it.copy(blockedStart = BlockedStart(ref, plan, done, e.message ?: "")) }
            true
        } else false
    }) {
        val out = api().startEri(ref, plan, force)
        out.ticket?.let { t -> _state.update { it.copy(ticket = Part(t)) } }
        tell(done)
    }

    /** «Esegui il piano»: the proposed plan of the ticket's session runs. */
    fun executePlan(ref: String, done: String) = eriAction(ref) {
        api().executePlan(ref)
        tell(done)
    }

    /** «Chiudi con PR»: the PR linked, the ticket closed (with [status], else the first «done»). */
    fun closeWithPr(ref: String, pr: String, status: String?, done: String) = eriAction(ref) {
        api().closeWithPr(ref, pr, status)
        tell(done)
    }

    /** [onError] returns true when it handled the error itself (otherwise [say] tells it). */
    private fun eriAction(ref: String, onError: (Throwable) -> Boolean = { false }, block: suspend () -> Unit) {
        _state.update { it.copy(eriBusy = true) }
        launchSafe({ e -> _state.update { it.copy(eriBusy = false) }; if (!onError(e)) say(e) }) {
            block()
            val t = api().ticket(ref)
            val e = runCatching { api().eri(ref) }.getOrNull()
            _state.update { it.copy(ticket = Part(t), eri = e ?: it.eri, eriBusy = false) }
            refreshAllOpen()
            t.project?.id?.let { loadProjectTickets(it) }
        }
    }

    private fun afterWrite(t: Ticket, text: String) {
        _state.update { it.copy(ticket = Part(t), message = text, saved = workStamp()) }
        refreshAllOpen()
        t.project?.id?.let { loadProjectTickets(it) }
        refreshTodayQuiet()
    }

    private fun refreshTodayQuiet() = launchSafe({ }) {
        val w = api().myWork()
        _state.update { it.copy(myWork = Part(w)) }
    }

    /** Create: a fresh idempotency key per sheet, so a retried tap never makes two tickets; then its files. */
    fun create(pid: String, draft: TicketDraft, idempotencyKey: String, done: String, files: List<PickedFile> = emptyList()) = launchSafe {
        val t = api().create(pid, draft, idempotencyKey)
        val ref = t.id.ifBlank { t.key }
        if (files.isNotEmpty()) sendFiles(ref, files, null)
        afterWrite(api().ticket(ref), done)
    }

    /** A versioned edit; on `409 tickets.conflict` the newest ticket is loaded and the person told. */
    fun update(ref: String, draft: TicketDraft, done: String) = launchSafe({ e -> conflictOr(ref, e) }) {
        val t = api().update(ref, draft)
        afterWrite(api().ticket(t.id.ifBlank { ref }), done)
    }

    fun transition(ref: String, status: String, version: Int?, done: String) = launchSafe({ e -> conflictOr(ref, e) }) {
        val t = api().transition(ref, status, version)
        afterWrite(api().ticket(t.id.ifBlank { ref }), done)
    }

    fun comment(ref: String, body: String, done: String, files: List<PickedFile> = emptyList()) = launchSafe {
        val c = api().comment(ref, body)
        if (files.isNotEmpty() && c.id.isNotBlank()) sendFiles(ref, files, c.id)
        afterWrite(api().ticket(ref), done)
    }

    /** A versioned change of one field from the sheet (type, priority, assignee): no editor, no close. */
    fun setField(ref: String, draft: TicketDraft, done: String) = launchSafe({ e -> conflictOr(ref, e) }) {
        val t = api().update(ref, draft)
        val fresh = api().ticket(t.id.ifBlank { ref })
        _state.update { it.copy(ticket = Part(fresh), message = done) }
        refreshAllOpen()
        fresh.project?.id?.let { loadProjectTickets(it) }
    }

    fun unassign(ref: String, version: Int, done: String) = launchSafe({ e -> conflictOr(ref, e) }) {
        api().unassign(ref, version)
        val fresh = api().ticket(ref)
        _state.update { it.copy(ticket = Part(fresh), message = done) }
        refreshAllOpen()
    }

    // ── attachments (SPEC §84) ───────────────────────────────────────────────
    /** Thumbnails and full views already fetched (memory only: the device may be shared). */
    private val images = ImageCache(MAX_IMAGE_CACHE)
    private val imagesLock = Mutex()

    /** The bytes of an attachment (an image asked inline), cached in memory. */
    suspend fun attachmentBytes(a: TicketAttachment): ByteArray {
        imagesLock.withLock { images.get(a.id) }?.let { return it }
        val b = api().attachment(a.id, inline = a.isImage)
        if (a.isImage) imagesLock.withLock { images.put(a.id, b) }
        return b
    }

    /** Files to the ticket (or to the person's comment [commentId]); too big ones are said, not sent. */
    fun attach(ref: String, files: List<PickedFile>, done: String) = launchSafe {
        val sent = sendFiles(ref, files, null)
        if (sent > 0) {
            val t = api().ticket(ref)
            _state.update { it.copy(ticket = Part(t), message = done) }
        }
    }

    fun deleteAttachment(ref: String, id: String, done: String) = launchSafe {
        api().deleteAttachment(id)
        imagesLock.withLock { images.remove(id) }
        val t = api().ticket(ref)
        _state.update { it.copy(ticket = Part(t), message = done) }
    }

    /** One by one, so one refusal does not lose the others; returns how many arrived. */
    private suspend fun sendFiles(ref: String, files: List<PickedFile>, commentId: String?): Int {
        var sent = 0
        val ok = files.filter { it.size in 1..WorkRules.MAX_FILE_BYTES }
        if (ok.size < files.size) say(BrainApiException(413, "tickets.file_too_large", "too large"))
        _state.update { it.copy(uploading = it.uploading + ok.size) }
        try {
            for (f in ok) {
                try {
                    api().upload(ref, f.bytes, f.name, f.mime, commentId)
                    sent++
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    say(e)
                }
                _state.update { it.copy(uploading = (it.uploading - 1).coerceAtLeast(0)) }
            }
        } finally {
            _state.update { it.copy(uploading = 0) }
        }
        return sent
    }

    private fun conflictOr(ref: String, e: Throwable) {
        say(e)
        if (e is BrainApiException && e.code == "tickets.conflict") openTicket(ref)
    }

    // ── Goals (SPEC §105) ──────────────────────────────────────────────────
    fun loadGoals(pid: String) {
        _state.update { it.copy(goals = it.goals + (pid to (it.goals[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(goals = it.goals + (pid to Part(it.goals[pid]?.data, error = e))) } }) {
            val g = api().goals(pid)
            _state.update { it.copy(goals = it.goals + (pid to Part(g))) }
        }
    }

    fun createGoal(pid: String, draft: io.github.enricof64.eri.shared.work.GoalDraft, done: String) = launchSafe {
        api().createGoal(pid, draft)
        loadGoals(pid)
        tell(done)
    }

    fun updateGoal(pid: String, goalId: String, json: String, done: String) = launchSafe {
        api().updateGoal(pid, goalId, json)
        loadGoals(pid)
        tell(done)
    }

    fun deleteGoal(pid: String, goalId: String, done: String) = launchSafe {
        api().deleteGoal(pid, goalId)
        loadGoals(pid)
        tell(done)
    }

    fun setTicketGoal(ref: String, goalId: String?, version: Int, done: String) = launchSafe {
        val t = api().setTicketGoal(ref, goalId, version)
        _state.update { it.copy(ticket = Part(t), message = done) }
        refreshAllOpen()
        t.project?.id?.let { loadProjectTickets(it) }
    }

    // ── Routines (SPEC §105) ───────────────────────────────────────────────
    fun loadRoutines(pid: String) {
        _state.update { it.copy(routines = it.routines + (pid to (it.routines[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(routines = it.routines + (pid to Part(it.routines[pid]?.data, error = e))) } }) {
            val r = api().routines(pid)
            _state.update { it.copy(routines = it.routines + (pid to Part(r))) }
        }
    }

    fun createRoutine(pid: String, draft: io.github.enricof64.eri.shared.work.RoutineDraft, done: String) = launchSafe {
        api().createRoutine(pid, draft)
        loadRoutines(pid)
        tell(done)
    }

    fun updateRoutine(pid: String, routineId: String, draft: io.github.enricof64.eri.shared.work.RoutineDraft, done: String) = launchSafe {
        api().updateRoutine(pid, routineId, draft)
        loadRoutines(pid)
        tell(done)
    }

    fun toggleRoutine(pid: String, routineId: String, enabled: Boolean, done: String) = launchSafe {
        val draft = io.github.enricof64.eri.shared.work.RoutineDraft(enabled = enabled)
        api().updateRoutine(pid, routineId, draft)
        loadRoutines(pid)
        tell(done)
    }

    fun deleteRoutine(pid: String, routineId: String, done: String) = launchSafe {
        api().deleteRoutine(pid, routineId)
        loadRoutines(pid)
        tell(done)
    }

    fun runRoutineNow(pid: String, routineId: String, done: String) = launchSafe {
        api().runRoutine(pid, routineId)
        loadRoutines(pid)
        tell(done)
    }

    // ── Budget (SPEC §105) ─────────────────────────────────────────────────
    fun loadBudget(pid: String) {
        _state.update { it.copy(budget = it.budget + (pid to (it.budget[pid] ?: Part()).copy(loading = true, error = null))) }
        launchSafe({ e -> _state.update { it.copy(budget = it.budget + (pid to Part(it.budget[pid]?.data, error = e))) } }) {
            val b = api().budget(pid)
            _state.update { it.copy(budget = it.budget + (pid to Part(b))) }
        }
    }

    fun setBudget(pid: String, draft: io.github.enricof64.eri.shared.work.BudgetLimitsDraft, done: String) = launchSafe {
        api().setBudget(pid, draft)
        loadBudget(pid)
        tell(done)
    }

    fun overrideBudget(pid: String, done: String) = launchSafe {
        api().overrideBudget(pid)
        loadBudget(pid)
        tell(done)
    }

    // ── Altro ────────────────────────────────────────────────────────────────
    fun loadAltro() {
        loadMembers()
        launchSafe({ _state.update { it.copy(connections = null) } }) {
            val c = app.repository.spacesApi().spaceConnections(spaceId)
            _state.update { it.copy(connections = c) }
        }
        launchSafe({ _state.update { it.copy(spaceIntegrations = Integrations(1, null, emptyList(), emptyList())) } }) {
            val ints = api().integrations()
            _state.update { it.copy(spaceIntegrations = ints) }
        }
        launchSafe({ _state.update { it.copy(spaceAgents = emptyList()) } }) {
            val agents = api().agents()
            _state.update { it.copy(spaceAgents = agents) }
        }
        launchSafe({ }) {
            val ps = _state.value.projects.data ?: app.repository.spacesApi().projects(spaceId).also { p -> _state.update { it.copy(projects = Part(p)) } }
            for (p in ps.filter { it.hasRepo }.take(MAX_CODE_CHIPS)) {
                runCatching { api().tracker(p.id) }.getOrNull()?.let { t -> _state.update { it.copy(trackers = it.trackers + (p.id to t)) } }
                runCatching { api().webhook(p.id) }.getOrNull()?.let { w -> _state.update { it.copy(webhooks = it.webhooks + (p.id to w)) } }
            }
        }
    }

    private companion object {
        const val MAX_CODE_CHIPS = 12
        /** Images kept in memory for the sheet (thumbnails and full views). */
        const val MAX_IMAGE_CACHE = 24L * 1024 * 1024
    }
}

/** Pictures kept in memory for the ticket sheet, the oldest used dropped first once they pass [limit] bytes. */
private class ImageCache(private val limit: Long) {
    private val map = LinkedHashMap<String, ByteArray>()
    private var bytes = 0L

    fun get(id: String): ByteArray? = map.remove(id)?.also { map[id] = it }

    fun put(id: String, value: ByteArray) {
        map.remove(id)?.let { bytes -= it.size }
        map[id] = value
        bytes += value.size
        while (bytes > limit && map.size > 1) {
            val eldest = map.entries.first()
            bytes -= eldest.value.size
            map.remove(eldest.key)
        }
    }

    fun remove(id: String) { map.remove(id)?.let { bytes -= it.size } }
}

/** A number that grows with every call (the wall clock in nanoseconds): «twice counts twice» for a request, «saved again» for a ticket. */
internal fun workStamp(): Long = kotlin.time.Clock.System.now().let { it.epochSeconds * 1_000_000_000L + it.nanosecondsOfSecond }
