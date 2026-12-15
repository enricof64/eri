// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.history

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.ChatCache
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.ConversationChange
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.ProjectCreate
import io.github.enricof64.eri.shared.history.ProjectPatch
import io.github.enricof64.eri.shared.history.ConvertRequest
import io.github.enricof64.eri.shared.history.MergeRequest
import io.github.enricof64.eri.shared.history.ProjectTarget
import io.github.enricof64.eri.shared.history.TrashedConversation
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.spaces.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * The side panel: category tabs with counts, projects, pinned, the paged list,
 * search with snippets, the archive and the mine/shared scope (SPEC §16.3–16.6).
 */
class HistoryViewModel(
    private val source: HistorySource,
    private val cache: ChatCache,
    private val bus: ConversationBus,
    private val describe: (Throwable) -> String,
    /** Search waits this long after the last keystroke. */
    private val searchDebounceMs: Long = 300,
    /** Last-seen times for the "unread" dots (device storage in the app). */
    private val seenStore: SeenStore = MemorySeenStore(),
    /** SPEC §78: «Recenti» and «Progetti» show every space (the person has work spaces). */
    everywhere: Boolean = false,
    /** SPEC §432: where the agent filter is kept on this device (per profile); memory-only by default. */
    private val agentFilterStore: io.github.enricof64.eri.shared.history.AgentFilterStore = io.github.enricof64.eri.shared.history.MemoryAgentFilterStore(),
    /** The scope the view model runs in; null = the usual one (main dispatcher). A host that owns its scope passes it. */
    scope: kotlinx.coroutines.CoroutineScope? = null,
    /** The sentence for a list that could not be read (the host's «could not load»); null = [describe]. */
    private val describeLoad: ((Throwable) -> String)? = null,
    /** false = the list is read when [refresh] is called, not at construction (a host that decides when). */
    loadOnInit: Boolean = true,
    /** true = a search with no connection reads the offline copy of the list, cut by title and preview (iOS Chat); false = it fails as before. */
    private val searchOffline: Boolean = false,
    /**
     * The conversations the list holds and the ones it shows as unread, each time the list changes (a load, a live update):
     * Android takes the notifications of the others out of the drawer, so the launcher badge matches the dots. Null = nothing to do.
     */
    private val onListed: ((known: Set<String>, unread: Set<String>) -> Unit)? = null,
    /** The user looked at a conversation ([markSeen]): Android clears its notification. */
    private val onSeen: ((id: String) -> Unit)? = null,
    /** SPEC §16.10: seen marks bound for the server are sent together after this long (coalesced per chat). */
    private val seenSyncDelayMs: Long = 800,
) : ViewModel(scope ?: io.github.enricof64.eri.chat.defaultViewModelScope()) {

    private val _state = MutableStateFlow(HistoryState(filter = HistoryFilter(everywhere = everywhere, agents = agentFilterStore.load()), seen = seenStore.all(), seenBaseline = seenStore.baseline))
    val state: StateFlow<HistoryState> = _state.asStateFlow()

    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    private var listJob: Job? = null

    init {
        viewModelScope.launch {
            bus.changes.collect { ch ->
                when (ch) {
                    is ConversationChange.Updated -> {
                        _state.update { HistoryPaging.upsert(it, ch.conversation) }
                        refreshCounts()
                    }
                    is ConversationChange.Deleted -> _state.update { HistoryPaging.remove(it, ch.id) }
                }
            }
        }
        if (onListed != null) viewModelScope.launch {
            // keyed on the lists, not on «seen»: opening a conversation clears its own notification (onSeen), and a list not yet
            // refreshed must not judge a push that arrived after it
            _state.map { it.pinned to it.items }.distinctUntilChanged().collect { (pinned, items) ->
                val st = _state.value
                val all = pinned + items
                onListed.invoke(all.mapTo(HashSet()) { it.id }, all.filterTo(HashSet()) { st.unread(it, null) }.mapTo(HashSet()) { it.id })
            }
        }
        if (loadOnInit) refresh()
    }

    // ── filters ─────────────────────────────────────────────────────────────

    fun setCategory(c: ChatCategory?) = setFilter { it.copy(category = c, projectId = null) }
    fun setScope(s: ConversationScope) = setFilter { it.copy(scope = s) }
    fun setArchived(on: Boolean) = setFilter { it.copy(archived = on) }
    /** SPEC §432: flips one agent (or the assistant) in the filter; kept on the device. */
    fun toggleAgent(id: String) = setAgents(io.github.enricof64.eri.shared.history.AgentFilter.toggle(_state.value.filter.agents, id))
    /**
     * The drawer's segmented control in one step (one reload): [category] and the agent filter together. The «Agenti»
     * segment is `selectSegment(null, every agent id)`; any other segment clears the agents.
     */
    fun selectSegment(category: ChatCategory?, agents: Set<String>) {
        if (agents != _state.value.filter.agents) agentFilterStore.save(agents)
        setFilter { it.copy(category = category, projectId = null, agents = agents) }
    }

    fun setAgents(agents: Set<String>) {
        if (agents == _state.value.filter.agents) return
        agentFilterStore.save(agents)
        setFilter { it.copy(agents = agents) }
    }

    /** The roster is known: an agent deleted since (or of another profile) leaves the filter, nothing could be listed under it. */
    fun dropGoneAgents(known: Set<String>) {
        val now = _state.value.filter.agents
        val kept = now.filterTo(LinkedHashSet()) { it == io.github.enricof64.eri.shared.history.AgentFilter.ASSISTANT || it in known }
        if (kept.size != now.size) setAgents(kept)
    }

    fun setProject(id: String?) = setFilter { it.copy(projectId = id, category = null) }
    /** SPEC §78: the space chip of «Recenti» (null = every space, `personal`, a work space id). */
    fun setSpace(id: String?) = setFilter { it.copy(space = id) }

    /** The user looked at [c] (opened it, or it changed while open): its dot goes away. */
    fun markSeen(id: String, updatedAt: Double) {
        if (updatedAt <= 0) return
        if ((_state.value.seen[id] ?: 0.0) >= updatedAt) return
        seenStore.markSeen(id, updatedAt)
        _state.update { it.copy(seen = it.seen + (id to updatedAt)) }
        onSeen?.invoke(id)
        queueSeen(id, updatedAt)
    }

    // ── the seen cursor on the server (SPEC §16.10) ───────────────────────────
    private val pendingSeen = LinkedHashMap<String, Double>()
    private var seenJob: Job? = null
    private var seenUnsupported = false

    /** Marks wait here until the server answers: a failed send is tried again with the next mark or list load. */
    private fun queueSeen(id: String, ts: Double) {
        if (seenUnsupported) return
        if (ts > (pendingSeen[id] ?: 0.0)) pendingSeen[id] = ts
        if (seenJob?.isActive == true) return
        seenJob = viewModelScope.launch {
            if (seenSyncDelayMs > 0) delay(seenSyncDelayMs)
            flushSeen()
        }
    }

    private suspend fun flushSeen() {
        while (pendingSeen.isNotEmpty() && !seenUnsupported) {
            val first = pendingSeen.entries.first()
            val id = first.key
            val ts = first.value
            try {
                source.markSeen(id, ts)
                if (pendingSeen[id] == ts) pendingSeen.remove(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                if (e.status in NEVER_RETRY) {
                    pendingSeen.remove(id)
                    // an older server has no such route: stop asking until the app restarts
                    val anyCursor = _state.value.let { s -> (s.pinned + s.items).any { it.seenAt != null } }
                    if (e.status == 405 || (e.status == 404 && !anyCursor)) seenUnsupported = true
                } else return    // offline or the server is down: the mark stays queued
            } catch (_: Exception) {
                return
            }
        }
    }

    /**
     * A list arrived: what this device saw after the server's cursor goes up (a mark that never got through, or one made
     * while offline). Only this device's own marks are sent, never a cursor the list itself brought.
     */
    private fun reconcileSeen(rows: List<HistoryConversation>) {
        val local = _state.value.seen
        for (c in rows) {
            val l = local[c.id] ?: continue
            if ((c.seenAt ?: 0.0) >= minOf(l, c.updatedAt)) continue     // the server already covers what was on screen
            queueSeen(c.id, l)
        }
    }

    fun setQuery(q: String) {
        if (q == _state.value.filter.query) return
        _state.update { it.copy(filter = it.filter.copy(query = q)) }
        loadFirstPage(debounce = q.isNotBlank())
    }

    private fun setFilter(change: (HistoryFilter) -> HistoryFilter) {
        val prev = _state.value.filter
        val next = change(prev)
        if (next == prev) return
        _state.update { it.copy(filter = next) }
        loadFirstPage(debounce = false)
        if (next.scope != prev.scope || next.archived != prev.archived) refreshCounts()
    }

    /** Everything again: counts, projects, pinned, first page. */
    fun refresh() {
        refreshCounts()
        viewModelScope.launch {
            try {
                val f = _state.value.filter
                val projects = if (f.everywhere) source.projectsEverywhere() else source.projects(f.scope)
                _state.update { it.copy(projects = projects) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // the list reports the error; projects keep the last known value
            }
        }
        loadFirstPage(debounce = false)
    }

    private fun refreshCounts() {
        val f = _state.value.filter
        viewModelScope.launch {
            try {
                val counts = source.categories(f.scope, f.archived)
                _state.update { s -> s.copy(counts = counts?.let { c -> ChatCategory.entries.associateWith { c.count(it) ?: 0 } }) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // counts are optional decoration
            }
        }
    }

    // ── paging ──────────────────────────────────────────────────────────────

    private fun loadFirstPage(debounce: Boolean) {
        listJob?.cancel()
        _state.update { it.copy(loading = true, error = null) }
        listJob = viewModelScope.launch {
            if (debounce) delay(searchDebounceMs)
            val f = _state.value.filter
            try {
                val (pinned, page) = coroutineScope {
                    val pinnedJob = async {
                        if (f.searching || f.archived) emptyList()
                        else HistoryPaging.visible(source.conversations(f.toQuery().copy(pinned = true, limit = 50)).results, f)
                    }
                    val first = fetchVisible(f, before = null)
                    pinnedJob.await() to first
                }
                val (_, rest) = HistoryPaging.split(HistoryPaging.append(emptyList(), page.results), f)
                _state.update {
                    if (it.filter != f) it
                    else it.copy(pinned = HistoryPaging.append(emptyList(), pinned), items = rest, nextBefore = page.nextBefore, loading = false, offline = false, error = null)
                }
                reconcileSeen(pinned + rest)
                if (!f.searching) runCatching { cache.saveList(f.cacheKey, ConversationListPage(pinned + rest, page.nextBefore)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val cached = if (e is BrainApiException && e.isNetwork && f.searching && searchOffline) runCatching {
                    cache.loadList(f.copy(query = "").cacheKey)?.let { page ->
                        ConversationListPage(HistoryPaging.visible(page.results, f).filter { r ->
                            r.title.contains(f.query.trim(), ignoreCase = true) || r.preview.contains(f.query.trim(), ignoreCase = true)
                        }, null)
                    }
                }.getOrNull() else if (e is BrainApiException && e.isNetwork && !f.searching) runCatching {
                    // an agent view never seen online: the same view without agents, cut here
                    cache.loadList(f.cacheKey) ?: if (f.agents.isEmpty()) null else cache.loadList(f.copy(agents = emptySet()).cacheKey)
                        ?.let { ConversationListPage(HistoryPaging.visible(it.results, f), it.nextBefore) }
                }.getOrNull() else null
                _state.update {
                    if (it.filter != f) it
                    else if (cached != null) {
                        val (p, r) = HistoryPaging.split(cached.results, f)
                        it.copy(pinned = p, items = r, nextBefore = null, loading = false, offline = true, error = null)
                    } else it.copy(loading = false, error = (describeLoad ?: describe)(e))
                }
            }
        }
    }

    /**
     * One page of the view. On servers that ignore `category=`, a page can be
     * entirely of other categories: keep reading (a few pages) until something shows.
     */
    private suspend fun fetchVisible(f: HistoryFilter, before: Double?): ConversationListPage {
        var cursor = before
        var rows = emptyList<HistoryConversation>()
        repeat(MAX_SKIP_PAGES) {
            val page = source.conversations(f.toQuery(before = cursor))
            rows = HistoryPaging.append(rows, HistoryPaging.visible(page.results, f))
            cursor = page.nextBefore
            if (rows.isNotEmpty() || cursor == null || f.searching) return ConversationListPage(rows, cursor)
        }
        return ConversationListPage(rows, cursor)
    }

    fun loadMore() {
        val s = _state.value
        if (!s.canLoadMore) return
        _state.update { it.copy(loadingMore = true) }
        val f = s.filter
        viewModelScope.launch {
            try {
                val page = fetchVisible(f, s.nextBefore)
                val (_, rest) = HistoryPaging.split(page.results, f)
                _state.update {
                    if (it.filter != f) it
                    else it.copy(items = HistoryPaging.append(it.items, rest.filter { r -> it.pinned.none { p -> p.id == r.id } }),
                        nextBefore = page.nextBefore, loadingMore = false)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loadingMore = false) }
                _notices.tryEmit(describe(e))
            }
        }
    }

    // ── conversation actions from the list ──────────────────────────────────

    fun rename(c: HistoryConversation, title: String) {
        val t = title.trim()
        if (t.isNotEmpty()) patch(c, ConversationPatch(title = t))
    }

    fun setPinned(c: HistoryConversation, pinned: Boolean) = patch(c, ConversationPatch(pinned = pinned))
    fun setArchived(c: HistoryConversation, archived: Boolean) = patch(c, ConversationPatch(archived = archived))
    fun moveToProject(c: HistoryConversation, projectId: String?) =
        patch(c, ConversationPatch(project = projectId?.let { ProjectTarget.Into(it) } ?: ProjectTarget.None))

    /** A failure of an action started outside this view model (a move), said like any other. */
    fun reportError(e: Throwable) { _notices.tryEmit(describe(e)) }

    /** Moves [c] and answers with the chat as the server has it (its space may have changed). Throws on failure. */
    suspend fun moveNow(c: HistoryConversation, projectId: String?): HistoryConversation {
        val updated = source.patchConversation(c.id, ConversationPatch(project = projectId?.let { ProjectTarget.Into(it) } ?: ProjectTarget.None))
        bus.updated(updated)
        return updated
    }

    /** The projects of every space the person belongs to: the destinations of a move. */
    suspend fun everyProjects(): List<io.github.enricof64.eri.shared.history.HistoryProject> = source.projectsEverywhere()

    private fun patch(c: HistoryConversation, p: ConversationPatch) {
        viewModelScope.launch {
            try {
                bus.updated(source.patchConversation(c.id, p))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    fun delete(c: HistoryConversation) {
        viewModelScope.launch {
            try {
                source.deleteConversation(c.id)
                runCatching { cache.remove(c.id) }
                bus.deleted(c.id)
                refreshCounts()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    // ── the trash (SPEC §74) ───────────────────────────────────────────────

    private val _trash = MutableStateFlow(TrashState())
    val trash: StateFlow<TrashState> = _trash.asStateFlow()

    fun loadTrash() {
        _trash.update { it.copy(loading = true) }
        viewModelScope.launch {
            try {
                val page = source.trash()
                _trash.value = TrashState(loaded = true, items = page.results, retentionDays = page.retentionDays)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _trash.update { it.copy(loading = false, loaded = true) }
                _notices.tryEmit(describe(e))
            }
        }
    }

    /** Back into the lists. */
    fun restore(item: TrashedConversation) = trashAction { source.restoreFromTrash(item.id); refresh() }

    /** Delete forever. */
    fun purge(item: TrashedConversation) = trashAction { source.purgeFromTrash(item.id) }

    /** «Svuota cestino». */
    fun emptyTrash() = trashAction { source.emptyTrash() }

    private fun trashAction(block: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
            loadTrash()
        }
    }

    // ── projects ────────────────────────────────────────────────────────────

    fun saveProject(
        existing: HistoryProject?, name: String, description: String, instructions: String, icon: String?, color: String?, owner: String?,
        /** Linked folders (SPEC §21); null = unchanged / not offered. */
        knowledgeFolders: List<KnowledgeFolder>? = null,
        /** Agent new chats of the project start with; null = the plain assistant. */
        defaultAgentId: String? = existing?.defaultAgentId,
    ) {
        val n = name.trim()
        if (n.isEmpty()) return
        viewModelScope.launch {
            try {
                val saved = if (existing == null) {
                    source.createProject(ProjectCreate(n, description.trim(), instructions.trim(), icon, color, owner,
                        defaultAgentId = defaultAgentId, knowledgeFolders = knowledgeFolders?.takeIf { it.isNotEmpty() }))
                } else {
                    source.updateProject(existing.id, ProjectLook.patch(existing, n, description, instructions, icon, color,
                        knowledgeFolders, defaultAgentId))
                }
                _state.update { s -> s.copy(projects = (s.projects.filterNot { it.id == saved.id } + saved).sortedBy { it.name.lowercase() }) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    /** Links / unlinks a project's folders from the project page (SPEC §21.7). */
    fun setProjectFolders(p: HistoryProject, folders: List<KnowledgeFolder>) {
        if (p.system) return
        viewModelScope.launch {
            try {
                val saved = source.updateProject(p.id, ProjectPatch(knowledgeFolders = folders))
                _state.update { s -> s.copy(projects = s.projects.map { if (it.id == saved.id) saved else it }) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    /** Edits ONE field of a project from its page (the custom instructions or the default agent); null leaves a field alone. */
    private fun patchProject(p: HistoryProject, patch: ProjectPatch) {
        if (p.system) return
        viewModelScope.launch {
            try {
                val saved = source.updateProject(p.id, patch)
                _state.update { s -> s.copy(projects = s.projects.map { if (it.id == saved.id) saved else it }) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    /** Pins / unpins a project for the caller (the list's «Pinned» section). */
    fun setProjectPinned(p: HistoryProject, pinned: Boolean) = patchProject(p, ProjectPatch(pinned = pinned))

    /** Custom instructions of a project, edited in place on its page. */
    fun setProjectInstructions(p: HistoryProject, instructions: String) {
        if (p.managed) return
        patchProject(p, ProjectPatch(instructions = instructions.trim()))
    }

    /** Default agent of a project, picked from its page; null = the plain assistant. */
    fun setProjectDefaultAgent(p: HistoryProject, agentId: String?) =
        patchProject(p, ProjectPatch(defaultAgentId = agentId.orEmpty()))

    /** Deletes the project; its conversations stay, without a project. */
    fun deleteProject(p: HistoryProject) {
        viewModelScope.launch {
            try {
                source.deleteProject(p.id)
                _state.update { s -> s.copy(projects = s.projects.filterNot { it.id == p.id }) }
                if (_state.value.filter.projectId == p.id) setProject(null) else loadFirstPage(debounce = false)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    // ── «Rendi progetto» (SPEC §98.4) ───────────────────────────────────────

    private fun patchConvert(f: (ConvertUi) -> ConvertUi) =
        _state.update { s -> s.convert?.let { s.copy(convert = f(it)) } ?: s }

    /** Opens the dialog; with a single target space it previews at once. */
    fun startConvert(p: HistoryProject, targets: List<Space>) {
        val c = ConvertUi(p, targets, targets.singleOrNull()?.id)
        _state.update { it.copy(convert = c) }
        previewConvert()
    }

    fun setConvertTarget(id: String) { patchConvert { it.copy(targetId = id, preview = null) }; previewConvert() }

    fun setConvertShare(b: Boolean) { patchConvert { it.copy(shareChats = b, preview = null) }; previewConvert() }

    private fun previewConvert() {
        val c = _state.value.convert ?: return
        val target = c.targetId ?: return
        patchConvert { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val r = source.convertProject(c.project.id, ConvertRequest(target, dryRun = true, shareChats = c.shareChats))
                patchConvert { if (it.targetId == target && it.shareChats == c.shareChats) it.copy(preview = r, loading = false) else it }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                patchConvert { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    /** Commits with the preview's plan id; on success the dialog closes and the folders reload. */
    fun confirmConvert() {
        val c = _state.value.convert ?: return
        val target = c.targetId ?: return
        val plan = c.preview?.planId ?: return
        if (c.blockers.isNotEmpty() || c.loading) return
        patchConvert { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                source.convertProject(c.project.id, ConvertRequest(target, dryRun = false, shareChats = c.shareChats, planId = plan))
                _state.update { it.copy(convert = null) }
                refresh()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                patchConvert { it.copy(loading = false, error = describe(e), preview = null) }
                previewConvert()
            }
        }
    }

    fun cancelConvert() = _state.update { it.copy(convert = null) }

    // ── «Unisci a un progetto» (SPEC §98.X) ──────────────────────────────────

    private fun patchMerge(f: (MergeUi) -> MergeUi) =
        _state.update { s -> s.merge?.let { s.copy(merge = f(it)) } ?: s }

    /** Opens the dialog; with a single target it previews at once. */
    fun startMerge(p: HistoryProject, targets: List<HistoryProject>) {
        val m = MergeUi(p, targets, targets.singleOrNull()?.id)
        _state.update { it.copy(merge = m) }
        previewMerge()
    }

    fun setMergeTarget(id: String) { patchMerge { it.copy(targetId = id, preview = null) }; previewMerge() }

    fun setMergeShare(b: Boolean) { patchMerge { it.copy(shareChats = b, preview = null) }; previewMerge() }

    private fun previewMerge() {
        val m = _state.value.merge ?: return
        val target = m.target ?: return
        patchMerge { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val r = source.mergeProject(m.project.id, MergeRequest(
                    target.spaceId ?: "", target.brainProjectId ?: "", dryRun = true, shareChats = m.shareChats
                ))
                patchMerge { if (it.targetId == m.targetId && it.shareChats == m.shareChats) it.copy(preview = r, loading = false) else it }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                patchMerge { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    /** Commits with the preview's plan id; on success the dialog closes and the folders reload. */
    fun confirmMerge() {
        val m = _state.value.merge ?: return
        val target = m.target ?: return
        val plan = m.preview?.planId ?: return
        if (m.blockers.isNotEmpty() || m.loading) return
        patchMerge { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                source.mergeProject(m.project.id, MergeRequest(
                    target.spaceId ?: "", target.brainProjectId ?: "", dryRun = false, shareChats = m.shareChats, planId = plan
                ))
                _state.update { it.copy(merge = null) }
                refresh()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                patchMerge { it.copy(loading = false, error = describe(e), preview = null) }
                previewMerge()
            }
        }
    }

    fun cancelMerge() = _state.update { it.copy(merge = null) }

    private companion object {
        const val MAX_SKIP_PAGES = 4
        /** Answers that will never change by waiting: the chat is gone or not ours, or the server predates §16.10. */
        val NEVER_RETRY = setOf(403, 404, 405, 422)
    }
}


/** The «Cestino» page (SPEC §74): chats deleted in the last [retentionDays]. */
data class TrashState(
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val items: List<TrashedConversation> = emptyList(),
    val retentionDays: Int = 30,
)
