// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

data class InboxState(
    val items: List<ConversationItem> = emptyList(),
    val filter: InboxFilter = InboxFilter(),
    /** First load, nothing to show yet. */
    val loading: Boolean = true,
    val refreshing: Boolean = false,
    val nextCursor: String? = null,
    /** The list is the offline copy: the server could not be reached. */
    val offline: Boolean = false,
    val error: MailError? = null,
    val accounts: List<MailboxInfo> = emptyList(),
    /** Changes waiting for the network. */
    val pending: Int = 0,
    /** Changes the server refused (rolled back): shown until dismissed. */
    val failures: List<OutboxEntry> = emptyList(),
    val snoozed: Int = 0,
    val cacheSize: CacheSize = CacheSize.DEFAULT,
    val stats: CacheStats = CacheStats(0, 0),
) {
    /** Whether the person can archive / star / read in [mailbox] (the server released writes and the mailbox switched them on). */
    fun canWrite(mailbox: String): Boolean = accounts.firstOrNull { it.id == mailbox }?.canWrite ?: false
}

data class ThreadState(val item: ConversationItem, val messages: List<ThreadMessage> = emptyList(), val loading: Boolean = true, val offline: Boolean = false, val error: MailError? = null)

data class SearchState(val query: String = "", val items: List<ConversationItem> = emptyList(), val loading: Boolean = false, val offline: Boolean = false, val nextCursor: String? = null, val error: MailError? = null, val skipped: List<SkippedMailbox> = emptyList())

/** A line the screen shows once (a snackbar): an action to undo, or a message. */
sealed interface MailNotice {
    data class Done(val item: ConversationItem, val op: MailOp) : MailNotice
    data class Snoozed(val item: ConversationItem, val untilMs: Long) : MailNotice
    data object NoWrite : MailNotice
    data class Refused(val count: Int) : MailNotice
}

/** The durations of the snooze menu. No time zone is assumed: «tomorrow» is 24 hours from now. */
enum class SnoozePreset(val ms: Long) { HOURS_3(3 * 3_600_000L), TOMORROW(24 * 3_600_000L), DAYS_3(3 * 24 * 3_600_000L), WEEK(7 * 24 * 3_600_000L) }

/** The state holder of the Mail screens: the inbox, the open conversation, the search, and the outbox, over one [MailRepository]. */
class MailController(private val repo: MailRepository, private val scope: CoroutineScope, private val nowMs: () -> Long) {
    private val gate = Mutex()
    private val _inbox = MutableStateFlow(InboxState(cacheSize = repo.cacheSize()))
    val inbox: StateFlow<InboxState> = _inbox.asStateFlow()
    private val _thread = MutableStateFlow<ThreadState?>(null)
    val thread: StateFlow<ThreadState?> = _thread.asStateFlow()
    private val _search = MutableStateFlow(SearchState())
    val search: StateFlow<SearchState> = _search.asStateFlow()
    private val _notice = MutableStateFlow<MailNotice?>(null)
    val notice: StateFlow<MailNotice?> = _notice.asStateFlow()

    /** Shows the offline copy at once, then asks the server. */
    fun start() { scope.launch { gate.withLock { showLocal(); _inbox.update { it.copy(loading = false) } } }; refresh(force = false) }

    /** Sends the outbox and reads the first page again. [force]: also try changes that are waiting out a back-off (a manual refresh, the network came back). */
    fun refresh(force: Boolean = true) {
        scope.launch {
            gate.withLock {
                _inbox.update { it.copy(refreshing = true) }
                val flush = repo.flushOutbox(force)
                if (flush.rolledBack.isNotEmpty()) _notice.value = MailNotice.Refused(flush.rolledBack.size)
                val boxes = runCatching { repo.mailboxes() }.getOrNull()
                val filter = _inbox.value.filter
                val r = repo.refreshInbox(filter)
                repo.wakeDue()
                repo.cache.evict(repo.cacheSize(), nowMs())
                _inbox.update { it.copy(items = r.items, nextCursor = r.nextCursor, offline = r.fromCache, error = r.error, refreshing = false, loading = false, accounts = boxes ?: it.accounts) }
                counters()
            }
        }
    }

    fun loadMore() {
        val cursor = _inbox.value.nextCursor ?: return
        scope.launch {
            gate.withLock {
                val r = repo.moreInbox(_inbox.value.filter, cursor)
                _inbox.update { s -> s.copy(items = (s.items + r.items).distinctBy { it.key }, nextCursor = if (r.error == null) r.nextCursor else cursor, error = r.error ?: s.error) }
            }
        }
    }

    fun setFilter(f: InboxFilter) {
        _inbox.update { it.copy(filter = f, loading = true) }
        scope.launch { gate.withLock { showLocal() } }
        refresh()
    }

    private fun showLocal() {
        val s = _inbox.value
        val r = repo.localInbox(s.filter)
        _inbox.update { it.copy(items = r.items, offline = false, loading = false) }
        counters()
    }

    private fun counters() = _inbox.update {
        it.copy(pending = repo.pendingCount(), failures = repo.failures(), snoozed = repo.snoozed().size, cacheSize = repo.cacheSize(), stats = repo.cache.stats())
    }

    // ── conversation ────────────────────────────────────────────────────────────

    fun open(item: ConversationItem) {
        _thread.value = ThreadState(item)
        scope.launch {
            var marked = false
            gate.withLock {
                val cached = repo.cache.messages(item.mailbox.id, item.cid)
                if (cached.isNotEmpty()) _thread.value = ThreadState(item, cached, loading = true)
                val r = repo.conversation(item.mailbox.id, item.cid)
                if (_thread.value?.item?.key == item.key) _thread.value = ThreadState(item, r.messages, loading = false, offline = r.fromCache, error = r.error)
                // opening a conversation reads it, where the mailbox takes writes (the same outbox as every other change)
                if (item.isUnread && repo.canWrite(item.mailbox.id)) { repo.act(item, MailOp.READ); refreshListLocal(); marked = true }
            }
            if (marked) refresh()
        }
    }

    fun close() { _thread.value = null }

    /** A collapsed older message the person opened. */
    fun loadBody(messageId: String) {
        val t = _thread.value ?: return
        scope.launch {
            gate.withLock {
                val b = repo.body(t.item.mailbox.id, t.item.cid, messageId) ?: return@withLock
                _thread.update { cur -> cur?.takeIf { it.item.key == t.item.key }?.copy(messages = cur.messages.map { if (it.id == messageId) it.copy(text = b.text ?: "") else it }) ?: cur }
            }
        }
    }

    // ── actions ─────────────────────────────────────────────────────────────────

    /** Archive, star, read. Applied at once; the notice carries the undo. */
    fun act(item: ConversationItem, op: MailOp) {
        scope.launch {
            gate.withLock {
                when (repo.act(item, op)) {
                    ActResult.NOT_ALLOWED -> _notice.value = MailNotice.NoWrite
                    ActResult.NOTHING_TO_DO -> Unit
                    else -> { _notice.value = MailNotice.Done(item, op); refreshListLocal() }
                }
            }
            refresh()
        }
    }

    /** The undo of the last notice: the opposite change (it cancels the queued one when it has not been sent yet). */
    fun undo(n: MailNotice) {
        when (n) {
            is MailNotice.Done -> { _notice.value = null; act(n.item, n.op.inverse) }
            is MailNotice.Snoozed -> { _notice.value = null; unsnooze(n.item) }
            else -> _notice.value = null
        }
    }

    fun snooze(item: ConversationItem, preset: SnoozePreset) {
        val until = nowMs() + preset.ms
        scope.launch { gate.withLock { repo.snooze(item, until); _notice.value = MailNotice.Snoozed(item, until); refreshListLocal() } }
    }

    fun unsnooze(item: ConversationItem) { scope.launch { gate.withLock { repo.unsnooze(item.mailbox.id, item.cid); refreshListLocal() } } }

    /** What is snoozed on this phone, with the conversation each one is, soonest first. */
    fun snoozedItems(): List<Pair<ConversationItem, DeviceSnooze>> =
        repo.snoozed().mapNotNull { s -> repo.cache.conversation(s.mailbox, s.cid)?.let { it to s } }

    fun dismissNotice() { _notice.value = null }
    fun dismissFailures() { scope.launch { gate.withLock { repo.dismissFailures(); counters() } } }

    /** The list as the cache has it now (a change or a snooze just made): a conversation that left the Inbox disappears, one brought back reappears. */
    private fun refreshListLocal() {
        _inbox.update { s -> s.copy(items = repo.localInbox(s.filter, limit = maxOf(50, s.items.size)).items) }
        counters()
    }

    // ── search ──────────────────────────────────────────────────────────────────

    fun runSearch(q: String) {
        if (q.isBlank()) { _search.value = SearchState(); return }
        _search.value = SearchState(query = q, loading = true)
        scope.launch {
            gate.withLock {
                val r = repo.search(q, _inbox.value.filter.accounts)
                if (_search.value.query == q) _search.value = SearchState(q, r.items, loading = false, offline = r.fromCache, nextCursor = r.nextCursor, error = r.error, skipped = r.skipped)
            }
        }
    }

    fun moreSearch() {
        val s = _search.value; val cursor = s.nextCursor ?: return
        scope.launch {
            gate.withLock {
                val r = repo.search(s.query, _inbox.value.filter.accounts, cursor)
                _search.update { cur -> if (cur.query != s.query) cur else cur.copy(items = (cur.items + r.items).distinctBy { it.key }, nextCursor = r.nextCursor, error = r.error) }
            }
        }
    }

    fun clearSearch() { _search.value = SearchState() }

    // ── settings ────────────────────────────────────────────────────────────────

    fun setCacheSize(size: CacheSize) { scope.launch { gate.withLock { repo.setCacheSize(size); refreshListLocal() } } }

    /** «Clear the offline copy» (not the outbox): the mail refills from the server. */
    fun clearCopy() {
        scope.launch {
            gate.withLock {
                val keep = repo.cache.outbox(); val snz = repo.cache.snoozes(); val size = repo.cacheSize()
                repo.cache.clear()
                keep.forEach(repo.cache::enqueue); snz.forEach(repo.cache::snooze); repo.cache.putSetting("cache_size", size.name)
                _inbox.update { it.copy(items = emptyList()) }
                counters()
            }
            refresh()
        }
    }
}
