// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.InboxCache
import io.github.enricof64.eri.shared.model.InboxLogic
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * The unread counter of the notification archive and the «something arrived» signal, shared by everything that shows them (the
 * badges of the bar and of the tile, the Notifiche section). One per app: Android's `Inbox` holds one, the iOS shell's
 * [SectionLoaders] another (SPEC 603).
 */
class InboxState {
    private val _unread = MutableStateFlow(0)
    val unread: StateFlow<Int> = _unread.asStateFlow()

    private val _changes = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
    /** Emitted when a notification arrives (or is read elsewhere): an open section reloads. */
    val changes: SharedFlow<Unit> = _changes.asSharedFlow()

    /** Archive rows the user read or deleted: [ids], or all of them when null; [at] is when the request left (epoch ms). */
    data class Resolved(val ids: Set<String>?, val at: Long)

    private val _resolved = MutableSharedFlow<Resolved>(extraBufferCapacity = 16)
    /**
     * Emitted once the server has taken a read/delete (never before: a failed call must not clear a notification the user did not
     * resolve). Android clears the matching system notifications, which the launcher badge counts; iOS has no use for it.
     */
    val resolved: SharedFlow<Resolved> = _resolved.asSharedFlow()

    fun setUnread(n: Int) { _unread.value = n.coerceAtLeast(0) }
    fun changed() { _changes.tryEmit(Unit) }
    fun resolved(ids: Set<String>?, at: Long = inboxNowMillis()) { _resolved.tryEmit(Resolved(ids, at)) }
}

internal fun inboxNowMillis(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

/** What Notifiche needs from a server (SPEC 603): a seam so the controller is tested without a network. */
interface InboxBackend {
    /** One page, newest first; [before] is the `nextBefore` of the previous one. */
    suspend fun page(unreadOnly: Boolean, category: String?, before: Double?): InboxPage
    suspend fun unread(): Int
    /** The requests ERI waits an answer for; empty when the profile does not approve. */
    suspend fun approvals(): List<ApprovalRequest>
    /** Marks one read; the server's counter after it, or null when the source does not say. */
    suspend fun markRead(id: String): Int?
    suspend fun markAllRead()
    /** Deletes one; the server's counter after it, or null when the source does not say. */
    suspend fun delete(id: String): Int?
    /** SPEC 705: the deep link (`brain://chat/<id>`) of the conversation of an infra alert; null when this source cannot open one. */
    suspend fun resumeInChat(eventId: String): String? = null
}

/**
 * The real thing: a [SectionsApi] per call (the profile can change under a screen). [withApprovals] = false where the app has no
 * screen to answer them (iOS), so the request is not even made.
 */
class ApiInboxBackend(private val withApprovals: Boolean = true, private val api: suspend () -> SectionsApi) : InboxBackend {
    override suspend fun page(unreadOnly: Boolean, category: String?, before: Double?) = api().notifications(unread = unreadOnly, category = category, before = before)
    override suspend fun unread() = api().notificationsUnread()
    override suspend fun approvals(): List<ApprovalRequest> = if (withApprovals) api().approvals("pending").results else emptyList()
    override suspend fun markRead(id: String): Int? = api().markNotificationRead(id).unread
    override suspend fun markAllRead() { api().markAllNotificationsRead() }
    override suspend fun delete(id: String): Int? = api().deleteNotification(id).unread
    override suspend fun resumeInChat(eventId: String): String? = api().resumeAlertInChat(eventId).deepLink
}

/** The same over a plain [SectionsBackend] (the dev fixture, the fakes of the tests): the filters are applied here, nothing is deleted on a server. */
class SectionsInboxBackend(private val b: SectionsBackend) : InboxBackend {
    override suspend fun page(unreadOnly: Boolean, category: String?, before: Double?): InboxPage {
        val p = b.notifications(before)
        return p.copy(results = p.results.filter { (!unreadOnly || !it.read) && (category == null || it.category == category) })
    }
    override suspend fun unread() = b.unread()
    override suspend fun approvals(): List<ApprovalRequest> = emptyList()
    override suspend fun markRead(id: String): Int? { b.markRead(id); return null }
    override suspend fun markAllRead() = b.markAllRead()
    override suspend fun delete(id: String): Int? = null
}

/** The list filter «only the unread»; any other value of [InboxUi.filter] is the key of a category, `null` is everything. */
const val INBOX_UNREAD = "unread"

/** What a change ended in; the screen turns it into one short sentence (a toast). */
sealed interface InboxNotice {
    data object AllMarked : InboxNotice
    /** «Riprendi in chat»: the server answered but nothing here can open the conversation. */
    data object NoChatApp : InboxNotice
    data class Failed(val kind: ErrorKind) : InboxNotice
}

data class InboxUi(
    val list: Load<List<InboxNotification>> = Load.Loading,
    val nextBefore: Double? = null,
    val loadingMore: Boolean = false,
    /** null = all; [INBOX_UNREAD]; or the key of a category. */
    val filter: String? = null,
    /** The list on screen comes from the copy on the phone (the server is unreachable). */
    val offline: Boolean = false,
    val expanded: Set<String> = emptySet(),
    /** Opened from a notification of the drawer: highlighted and scrolled into view. */
    val focus: String? = null,
    val notice: InboxNotice? = null,
    /** P9 ops: the requests of ERI waiting for Approve / Deny (empty when the profile does not approve). */
    val approvals: List<ApprovalRequest> = emptyList(),
    /** Id of the notification whose «Riprendi in chat» is in flight (one at a time; the button waits). */
    val resuming: String? = null,
)

/**
 * Notifiche as Android's view model did it, without the `ViewModel`: [start] loads (the copy on the phone first, when there is
 * one), [reset] is another profile, the scope is the host's. [cache] keeps the first unfiltered page per profile, for the times the
 * server cannot be reached.
 */
class NotificationsController(
    private val backend: InboxBackend,
    private val scope: CoroutineScope,
    private val inbox: InboxState,
    private val cache: InboxCache? = null,
    private val profileId: () -> String? = { null },
) {
    private val _state = MutableStateFlow(InboxUi())
    val state: StateFlow<InboxUi> = _state.asStateFlow()
    val unread: StateFlow<Int> get() = inbox.unread
    private var job: Job? = null
    private var changes: Job? = null
    private var started = false

    /** The first load, once. True when this call did it (a screen that comes back finds what it left). */
    fun start(): Boolean {
        if (started) return false
        started = true
        showCache()
        reload()
        watch()
        return true
    }

    /** A push arrived (or one was read from the drawer) while the section is open: load again. */
    private fun watch() {
        changes?.cancel()
        changes = scope.launch { inbox.changes.collect { reload() } }
    }

    /** Another profile: the rows are another person's. */
    fun reset() {
        job?.cancel()
        started = true
        _state.value = InboxUi()
        showCache()
        reload()
        watch()
    }

    /** Fixed sample data, no server (the design gallery and the screenshots). */
    fun preview(
        list: List<InboxNotification>,
        approvals: List<ApprovalRequest> = emptyList(),
        offline: Boolean = false,
        nextBefore: Double? = null,
        expanded: Set<String> = emptySet(),
    ) {
        job?.cancel()
        _state.update { it.copy(list = Load.Loaded(list), offline = offline, approvals = approvals, nextBefore = nextBefore, expanded = expanded) }
    }

    private fun showCache() {
        val pid = profileId() ?: return
        if (_state.value.filter != null) return
        cache?.load(pid)?.let { p -> _state.update { it.copy(list = Load.Loaded(p.results, refreshing = true), nextBefore = p.nextBefore) } }
    }

    private val items: List<InboxNotification> get() = (_state.value.list as? Load.Loaded)?.value ?: emptyList()

    /** The first page without filters is also the copy on the phone. */
    private fun persist() {
        val pid = profileId() ?: return
        if (_state.value.filter == null) cache?.save(pid, InboxPage(items, _state.value.nextBefore, inbox.unread.value))
    }

    fun reload() {
        job?.cancel()
        _state.update { s -> s.copy(list = (s.list as? Load.Loaded)?.copy(refreshing = true, refreshError = null) ?: Load.Loading) }
        val f = _state.value.filter
        refreshApprovals()
        job = scope.launch {
            try {
                val page = withUiTimeout { backend.page(f == INBOX_UNREAD, f?.takeIf { it != INBOX_UNREAD }, null) }
                inbox.setUnread(page.unread)
                _state.update { it.copy(list = Load.Loaded(page.results), nextBefore = page.nextBefore, offline = false) }
                if (f == null) profileId()?.let { cache?.save(it, page) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val shown = (_state.value.list as? Load.Loaded)?.value
                if (shown != null) _state.update { it.copy(list = Load.Loaded(shown), offline = true) }
                else _state.update { it.copy(list = Load.Failed(UiError.classify(e))) }
            }
        }
    }

    /**
     * The requests waiting for an answer. A profile that does not approve (403) or a server without approvals (503) simply gives an
     * empty list.
     */
    fun refreshApprovals() {
        scope.launch {
            val list = try {
                backend.approvals()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                emptyList()
            }
            _state.update { it.copy(approvals = list) }
        }
    }

    /** Runs [block]; a failure becomes [onError] with the kind of failure (cancellation passes through). */
    private fun guard(onError: (ErrorKind) -> Unit, block: suspend () -> Unit) {
        scope.launch {
            try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) { onError(UiError.classify(e)) }
        }
    }

    fun loadMore() {
        val before = _state.value.nextBefore ?: return
        if (_state.value.loadingMore) return
        val f = _state.value.filter
        _state.update { it.copy(loadingMore = true) }
        guard({ kind -> _state.update { it.copy(loadingMore = false, notice = InboxNotice.Failed(kind)) } }) {
            val page = backend.page(f == INBOX_UNREAD, f?.takeIf { it != INBOX_UNREAD }, before)
            _state.update { it.copy(list = Load.Loaded(InboxLogic.append(items, page.results)), nextBefore = page.nextBefore, loadingMore = false) }
        }
    }

    fun setFilter(f: String?) {
        if (f == _state.value.filter) return
        _state.update { it.copy(filter = f, list = Load.Loading, nextBefore = null) }
        if (f == null) showCache()
        reload()
    }

    fun toggleExpand(id: String) = _state.update {
        it.copy(expanded = if (id in it.expanded) it.expanded - id else it.expanded + id)
    }

    /** Marks one read: the card greys at once, the counter follows, the server is told (a failure is silent: it aligns on the next load). */
    fun markRead(id: String) {
        val n = items.firstOrNull { it.id == id } ?: return
        if (n.read) return
        _state.update { it.copy(list = Load.Loaded(InboxLogic.markRead(items, id))) }
        inbox.setUnread(inbox.unread.value - 1)
        val at = inboxNowMillis()
        guard({}) {
            backend.markRead(id)?.let(inbox::setUnread)
            inbox.resolved(setOf(id), at)
            persist()
        }
    }

    /** Opened from outside (a notification without a deep link): read, expanded and highlighted. */
    fun focus(id: String) {
        _state.update { it.copy(focus = id, expanded = it.expanded + id) }
        val at = inboxNowMillis()
        if (items.any { it.id == id }) markRead(id) else guard({}) {
            backend.markRead(id)?.let(inbox::setUnread)
            inbox.resolved(setOf(id), at)
            reload()
        }
    }

    fun clearFocus() = _state.update { it.copy(focus = null) }

    private fun refreshUnread() {
        scope.launch { runCatching { backend.unread() }.onSuccess(inbox::setUnread) }
    }

    fun markAllRead() {
        val before = items
        _state.update { it.copy(list = Load.Loaded(InboxLogic.markAllRead(items))) }
        inbox.setUnread(0)
        val at = inboxNowMillis()
        guard({ kind -> _state.update { it.copy(list = Load.Loaded(before), notice = InboxNotice.Failed(kind)) }; refreshUnread() }) {
            backend.markAllRead()
            inbox.resolved(null, at)
            persist()
            _state.update { it.copy(notice = InboxNotice.AllMarked) }
        }
    }

    fun delete(id: String) {
        val before = items
        val n = before.firstOrNull { it.id == id } ?: return
        _state.update { it.copy(list = Load.Loaded(before.filter { x -> x.id != id })) }
        if (!n.read) inbox.setUnread(inbox.unread.value - 1)
        val at = inboxNowMillis()
        guard({ kind -> _state.update { it.copy(list = Load.Loaded(before), notice = InboxNotice.Failed(kind)) }; refreshUnread() }) {
            backend.delete(id)?.let(inbox::setUnread)
            inbox.resolved(setOf(id), at)
            persist()
        }
    }

    /**
     * «Riprendi in chat» (SPEC 705) on an infra alert: asks the server for the alert's conversation (created once, reused after) and hands
     * its deep link to [open]; true = it opened. A failure is the usual sentence; nothing else changes on screen.
     */
    fun resume(n: InboxNotification, open: (String) -> Boolean) {
        val event = n.resumeEvent ?: return
        if (_state.value.resuming != null) return
        _state.update { it.copy(resuming = n.id) }
        markRead(n.id)
        guard({ kind -> _state.update { it.copy(resuming = null, notice = InboxNotice.Failed(kind)) } }) {
            val link = backend.resumeInChat(event)
            val opened = link != null && open(link)
            _state.update { it.copy(resuming = null, notice = if (opened) it.notice else InboxNotice.NoChatApp) }
        }
    }

    fun noticeShown() = _state.update { it.copy(notice = null) }
}
