// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.tasks.data.CachedTickets
import io.github.enricof64.eri.tasks.data.ItemsCache
import io.github.enricof64.eri.tasks.data.ItemsResponse
import io.github.enricof64.eri.tasks.data.ProjectChoice
import io.github.enricof64.eri.tasks.data.ProjectChoices
import io.github.enricof64.eri.tasks.data.RemoteItem
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.domain.ItemDue
import io.github.enricof64.eri.tasks.domain.ItemFilter
import io.github.enricof64.eri.tasks.domain.ItemKind
import io.github.enricof64.eri.tasks.domain.ItemRow
import io.github.enricof64.eri.tasks.domain.ItemWho
import io.github.enricof64.eri.tasks.domain.ItemsView
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlin.time.Instant

/** Where the tickets of the list come from right now. */
enum class TicketSource {
    /** Asked just now. */
    Live,
    /** The last good answer: the network or the server is away. The rows say «not updated». */
    Cached,
    /** Never asked successfully (offline since the start, or no work space): only tasks. */
    None,
}

data class ItemsUi(
    val rows: List<ItemRow> = emptyList(),
    val filter: ItemFilter = ItemFilter(),
    /** The projects to filter by and to assign a task to (cached, so also offline). */
    val projects: List<ProjectChoice> = emptyList(),
    val tickets: TicketSource = TicketSource.None,
    /** When the tickets were read (epoch ms), for «not updated since …». */
    val ticketsAt: Long? = null,
    /** Some work spaces did not answer: their tickets may be missing. */
    val partial: Boolean = false,
    val truncated: Boolean = false,
    val loading: Boolean = false,
    val loaded: Boolean = false,
)

/**
 * «Tutto»: the tasks (the local store, so it works offline and follows the ctag sync) and the tickets (the server, last
 * good answer kept) in one filtered list. Tasks are never fetched through `/v1/items`: that would make the list worse than
 * the phone's own copy. Pure logic over [TaskStore]; tested on the JVM (ItemsViewModelTest).
 */
class ItemsViewModel(
    private val store: TaskStore,
    private val zone: () -> TimeZone = { TimeZone.currentSystemDefault() },
    private val clock: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
    /** `GET /v1/items?type=ticket` (throws when offline or refused); null = no server. */
    private val tickets: (suspend () -> ItemsResponse)? = null,
    /** `GET /v1/items/projects` (throws when offline or refused); null = no server. */
    private val projects: (suspend () -> ProjectChoices)? = null,
) : ViewModel() {
    private data class Remote(val source: TicketSource = TicketSource.None, val at: Long? = null, val items: List<RemoteItem> = emptyList(),
                              val partial: Boolean = false, val truncated: Boolean = false, val loading: Boolean = false)

    private val filter = MutableStateFlow(ItemFilter())
    private val remote = MutableStateFlow(Remote())
    private val _ui = MutableStateFlow(ItemsUi())
    val ui: StateFlow<ItemsUi> = _ui.asStateFlow()

    init {
        viewModelScope.launch {
            val c = ItemsCache.decodeTickets(store.meta(ItemsCache.META_TICKETS))
            if (c != null) remote.update { it.copy(source = TicketSource.Cached, at = c.at, items = c.items, partial = c.partial.isNotEmpty()) }
            combine(store.changes, filter, remote) { _, f, r -> f to r }.collectLatest { (f, r) -> recompute(f, r) }
        }
    }

    private suspend fun recompute(f: ItemFilter, r: Remote) {
        val tz = zone()
        val now = Instant.fromEpochMilliseconds(clock())
        val hidden = store.meta(SyncEngine.META_HIDDEN_LISTS)?.split('\n')?.filter { it.isNotBlank() }?.toSet().orEmpty()
        val projectList = ItemsCache.decodeProjects(store.meta(ItemsCache.META_PROJECTS))
        val rows = ItemsView.rows(store.all(), r.items, projectList, f, store.meta(SyncEngine.META_ME), now, tz, hidden)
        _ui.value = ItemsUi(rows, f, ItemsView.filterProjects(projectList), r.source, r.at, r.partial, r.truncated, r.loading, loaded = true)
    }

    // ── filters ─────────────────────────────────────────────────────────────
    fun setKind(k: ItemKind?) = filter.update { it.copy(kind = k) }
    fun setProject(id: String?) = filter.update {
        // a project without tickets next to a «Ticket» chip would be an empty list: the chip gives way
        val kind = if (it.kind == ItemKind.Ticket && !ItemsView.ticketsPossible(_ui.value.projects, id)) null else it.kind
        it.copy(projectId = id, kind = kind)
    }
    fun setDue(d: ItemDue) = filter.update { it.copy(due = d) }
    fun setWho(w: ItemWho) = filter.update { it.copy(who = w) }
    fun clearFilters() { filter.value = ItemFilter() }

    // ── server ──────────────────────────────────────────────────────────────

    /** Asks the server for the tickets and the projects; on failure the last good ones stay, marked as cached. */
    fun refresh() {
        viewModelScope.launch {
            remote.update { it.copy(loading = true) }
            refreshProjectsNow()
            val ask = tickets
            if (ask == null) { remote.update { it.copy(loading = false) }; return@launch }
            try {
                val r = ask()
                val now = clock()
                val items = r.items.filter { it.type == "ticket" }
                store.setMeta(ItemsCache.META_TICKETS, ItemsCache.encodeTickets(CachedTickets(items, now, r.partial)))
                remote.value = Remote(TicketSource.Live, now, items, r.partial.isNotEmpty(), r.truncated, false)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // offline, token, server down: the tasks are still complete; the tickets are the last ones we saw
                remote.update { it.copy(source = if (it.items.isEmpty() && it.at == null) TicketSource.None else TicketSource.Cached, loading = false) }
            }
        }
    }

    /** For the task editor's project field: the projects, without the tickets. */
    fun refreshProjects() { viewModelScope.launch { refreshProjectsNow() } }

    private suspend fun refreshProjectsNow() {
        val ask = projects ?: return
        try {
            val p = ask().projects
            store.setMeta(ItemsCache.META_PROJECTS, ItemsCache.encodeProjects(p))
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // keep the cached names
        }
    }
}
