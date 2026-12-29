// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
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
    /** When (epoch ms) the server last confirmed [accounts]; 0 = not yet. The drawer says «updated …» from it. */
    val mailboxesAt: Long = 0L,
    /** Changes waiting for the network. */
    val pending: Int = 0,
    /** Changes the server refused (rolled back): shown until dismissed. */
    val failures: List<OutboxEntry> = emptyList(),
    val snoozed: Int = 0,
    val cacheSize: CacheSize = CacheSize.DEFAULT,
    val stats: CacheStats = CacheStats(0, 0),
    /** What the drawer has selected (the filter above is derived from it). */
    val selection: MailSelection = MailSelection.AllAccounts,
    /** The folders of each mailbox the drawer opened, with their counts. */
    val folders: Map<String, List<FolderInfo>> = emptyMap(),
    val features: MailFeatures = MailFeatures(),
    /** Multi-select: the [ConversationItem.key]s ticked in the list (empty = not selecting). */
    val selected: Set<String> = emptySet(),
    val swipeRight: SwipeAction = SwipeAction.ARCHIVE,
    val swipeLeft: SwipeAction = SwipeAction.SNOOZE,
    /** The tone the writing assistant starts from. */
    val tone: AssistTone = AssistTone.NEUTRAL,
    /** Opening an unread conversation marks it read after a short pause (only where the mailbox takes writes). */
    val markReadOnOpen: Boolean = true,
) {
    val persons: List<MailboxInfo> get() = accounts.filter { !it.isAgent }
    val agents: List<MailboxInfo> get() = accounts.filter { it.isAgent }
    val selecting: Boolean get() = selected.isNotEmpty()
    /** Whether the person can archive / star / read in [mailbox] (the server released writes and the mailbox switched them on). */
    fun canWrite(mailbox: String): Boolean = accounts.firstOrNull { it.id == mailbox }?.canWrite ?: false
}

data class ThreadState(val item: ConversationItem, val messages: List<ThreadMessage> = emptyList(), val loading: Boolean = true, val offline: Boolean = false, val error: MailError? = null)

data class SearchState(val query: String = "", val items: List<ConversationItem> = emptyList(), val loading: Boolean = false, val offline: Boolean = false, val nextCursor: String? = null, val error: MailError? = null, val skipped: List<SkippedMailbox> = emptyList(), val everywhere: Boolean = false)

/** What a swipe on a row does (settable per direction in Settings). */
enum class SwipeAction { NONE, ARCHIVE, TRASH, READ, STAR, SNOOZE }

/** What the drawer can select. Smart views are across all the person's accounts. */
sealed interface MailSelection {
    data object AllAccounts : MailSelection
    enum class Smart { STARRED, TO_READ, TO_REPLY }
    data class SmartView(val view: Smart) : MailSelection
    /** [folder] is the server's folder id; `INBOX` is the Inbox. */
    data class Folder(val mailbox: String, val folder: String = ConversationItem.INBOX) : MailSelection

    companion object {
        /** The list filter a selection stands for. */
        fun filterOf(s: MailSelection): InboxFilter = when (s) {
            AllAccounts -> InboxFilter()
            is SmartView -> when (s.view) {
                Smart.STARRED -> InboxFilter(starredOnly = true)
                Smart.TO_READ -> InboxFilter(unreadOnly = true)
                Smart.TO_REPLY -> InboxFilter(view = "needs_reply")
            }
            is Folder -> InboxFilter(accounts = listOf(s.mailbox), container = s.folder.takeIf { it != ConversationItem.INBOX })
        }
    }
}

/** A line the screen shows once (a snackbar): an action to undo, or a message. */
sealed interface MailNotice {
    data class Done(val item: ConversationItem, val op: MailOp) : MailNotice
    data class Snoozed(val item: ConversationItem, val untilMs: Long) : MailNotice
    /** [count] conversations changed at once; Undo applies the opposite to all of them. */
    data class Bulk(val items: List<ConversationItem>, val op: MailOp, val count: Int) : MailNotice
    data object NoWrite : MailNotice
    data class Refused(val count: Int) : MailNotice
}

/** The durations of the snooze menu. No time zone is assumed: «tomorrow» is 24 hours from now. */
enum class SnoozePreset(val ms: Long) { HOURS_3(3 * 3_600_000L), TOMORROW(24 * 3_600_000L), DAYS_3(3 * 24 * 3_600_000L), WEEK(7 * 24 * 3_600_000L) }

/** The state holder of the Mail screens: the inbox, the open conversation, the search, and the outbox, over one [MailRepository]. */
/** How long a list of mailboxes read from the server counts as fresh for the light refresh (foreground, the periodic look). */
const val MAILBOXES_TTL_MS = 30_000L

class MailController(private val repo: MailRepository, private val scope: CoroutineScope, private val readDelayMs: Long = 1_500L, private val nowMs: () -> Long) {
    /** For the screens that read or write outside the lists (HTML, attachments, compose, AI assist). */
    val backend: MailBackend get() = repo.backend

    private val gate = Mutex()

    /** Star / «unread from here» on single messages made while the server could not be reached: kept on the phone, resumed by [refresh], visible and cancellable. */
    val messageQueue = MessageOpQueue(repo.cache, repo.backend, nowMs)
    val queued: StateFlow<List<QueuedMessageOp>> = messageQueue.entries
    private val _inbox = MutableStateFlow(InboxState(cacheSize = repo.cacheSize()))
    val inbox: StateFlow<InboxState> = _inbox.asStateFlow()
    private val _thread = MutableStateFlow<ThreadState?>(null)
    val thread: StateFlow<ThreadState?> = _thread.asStateFlow()
    private val _search = MutableStateFlow(SearchState())
    val search: StateFlow<SearchState> = _search.asStateFlow()
    private val _notice = MutableStateFlow<MailNotice?>(null)
    val notice: StateFlow<MailNotice?> = _notice.asStateFlow()

    /** Shows the offline copy at once, then asks the server. */
    fun start() {
        _inbox.update { it.copy(swipeRight = swipeOf("swipe_right", SwipeAction.ARCHIVE), swipeLeft = swipeOf("swipe_left", SwipeAction.SNOOZE), tone = AssistTone.entries.firstOrNull { t -> t.wire == repo.cache.setting("assist_tone") } ?: AssistTone.NEUTRAL, markReadOnOpen = repo.cache.setting("mark_read_on_open") != "0") }
        startLists()
    }

    private fun swipeOf(key: String, default: SwipeAction) = SwipeAction.entries.firstOrNull { it.name == repo.cache.setting(key) } ?: default
    fun setSwipe(right: Boolean, a: SwipeAction) {
        repo.cache.putSetting(if (right) "swipe_right" else "swipe_left", a.name)
        _inbox.update { if (right) it.copy(swipeRight = a) else it.copy(swipeLeft = a) }
    }
    fun setMarkReadOnOpen(on: Boolean) { repo.cache.putSetting("mark_read_on_open", if (on) "1" else "0"); _inbox.update { it.copy(markReadOnOpen = on) } }
    fun setTone(t: AssistTone) { repo.cache.putSetting("assist_tone", t.wire); _inbox.update { it.copy(tone = t) } }

    /** The action of a swipe on [item]; snooze and the no-op are the screen's business. */
    fun swipe(item: ConversationItem, a: SwipeAction) {
        when (a) {
            SwipeAction.ARCHIVE -> act(item, MailOp.ARCHIVE)
            SwipeAction.TRASH -> act(item, MailOp.TRASH)
            SwipeAction.READ -> act(item, if (item.isUnread) MailOp.READ else MailOp.UNREAD)
            SwipeAction.STAR -> act(item, if (item.starred) MailOp.UNSTAR else MailOp.STAR)
            SwipeAction.SNOOZE, SwipeAction.NONE -> Unit
        }
    }

    private fun startLists() { scope.launch { gate.withLock { showLocal(); _inbox.update { it.copy(loading = false) } } }; refresh(force = false); loadFeatures() }

    /** Sends the outbox and reads the first page again. [force]: also try changes that are waiting out a back-off (a manual refresh, the network came back). */
    fun refresh(force: Boolean = true) {
        scope.launch {
            gate.withLock {
                _inbox.update { it.copy(refreshing = true) }
                val flush = repo.flushOutbox(force)
                if (flush.rolledBack.isNotEmpty()) _notice.value = MailNotice.Refused(flush.rolledBack.size)
                flushQueue(force)
                val boxes = runCatching { repo.mailboxes() }.getOrNull()
                if (boxes != null) applyMailboxes(boxes)
                val filter = _inbox.value.filter
                val r = try { repo.refreshInbox(filter) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { InboxResult(emptyList(), null, fromCache = true, error = MailError(MailErrorKind.SERVER, "bad_answer", "unexpected answer", e)) }
                repo.wakeDue()
                repo.cache.evict(repo.cacheSize(), nowMs())
                _inbox.update { it.copy(items = r.items.distinctBy { i -> i.key }, nextCursor = r.nextCursor, offline = r.fromCache, error = r.error, refreshing = false, loading = false, accounts = boxes ?: it.accounts) }
                counters()
            }
        }
    }

    /**
     * Reads the server's list of mailboxes again (an address or alias added or removed there shows without an app update). The list is
     * never written in the app: a short cache ([MAILBOXES_TTL_MS]) only spares the server, [force] skips it (pull to refresh, the server
     * said «mailboxes changed»). A failure keeps the last list and says nothing.
     */
    fun refreshMailboxes(force: Boolean = false) {
        val last = _inbox.value.mailboxesAt
        if (!force && last != 0L && nowMs() - last < MAILBOXES_TTL_MS) return
        scope.launch {
            val boxes = runCatching { repo.mailboxes() }.getOrNull() ?: return@launch
            applyMailboxes(boxes)
        }
    }

    /**
     * While the app is in front: the list is read now (short cache), then kept current from the server's own word, `mailboxes_changed` on its
     * event stream. A server with the stream off, or a connection that drops, is looked at again after a growing wait (5 s up to 10 min), and
     * each look also reads the list: the stream is the fast path, never the only one. Cancel it when the app leaves the front.
     */
    suspend fun followServer() {
        var wait = 5_000L
        while (true) {
            refreshMailboxes()
            val t0 = nowMs()
            runCatching { repo.backend.mailboxEvents().collect { refreshMailboxes(force = true) } }.onFailure { if (it is kotlinx.coroutines.CancellationException) throw it }
            wait = if (nowMs() - t0 >= 30_000L) 5_000L else (wait * 2).coerceAtMost(600_000L)
            kotlinx.coroutines.delay(wait)
        }
    }

    /** Takes the server's list as the truth: what is gone disappears (and a selection that pointed at it falls back to «all accounts»). */
    private fun applyMailboxes(boxes: List<MailboxInfo>) {
        val ids = boxes.map { it.id }.toSet()
        var dropped = false
        _inbox.update { s ->
            val sel = s.selection
            val goneSel = sel is MailSelection.Folder && sel.mailbox !in ids
            dropped = goneSel
            s.copy(accounts = boxes, mailboxesAt = nowMs(), folders = s.folders.filterKeys { it in ids },
                selection = if (goneSel) MailSelection.AllAccounts else s.selection)
        }
        if (dropped) setFilter(MailSelection.filterOf(MailSelection.AllAccounts))
    }

    fun loadMore() {
        val cursor = _inbox.value.nextCursor ?: return
        scope.launch {
            gate.withLock {
                val r = try { repo.moreInbox(_inbox.value.filter, cursor) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { InboxResult(emptyList(), cursor, fromCache = true, error = MailError(MailErrorKind.SERVER, "bad_answer", "unexpected answer", e)) }
                _inbox.update { s -> s.copy(items = (s.items + r.items).distinctBy { it.key }, nextCursor = if (r.error == null) r.nextCursor else cursor, error = r.error ?: s.error) }
            }
        }
    }

    fun setFilter(f: InboxFilter) {
        // a folder or an agent's mailbox has no offline copy: empty list and spinner NOW (the refresh below fills it), never «empty» and never the old list
        val online = repo.onlineOnly(f)
        _inbox.update { it.copy(filter = f, loading = true, selected = emptySet(), items = if (online) emptyList() else it.items, offline = false) }
        if (!online) scope.launch { gate.withLock { showLocal() } }
        refresh()
    }

    /** The drawer picked something: the list follows, and a mailbox's folders are read for the drawer. */
    fun select(sel: MailSelection) {
        _inbox.update { it.copy(selection = sel) }
        setFilter(MailSelection.filterOf(sel))
        if (sel is MailSelection.Folder) loadFolders(sel.mailbox)
    }

    /** Reads the folder list (and counts) of [mailbox] for the drawer; keeps the last one when the server cannot be reached. */
    fun loadFolders(mailbox: String) {
        scope.launch {
            val r = repo.folders(mailbox)
            if (r.folders.isNotEmpty()) _inbox.update { it.copy(folders = it.folders + (mailbox to r.folders)) }
        }
    }

    private fun loadFeatures() { scope.launch { val f = repo.features(); _inbox.update { it.copy(features = f) } } }

    // ── multi-select ────────────────────────────────────────────────────────────

    fun toggleSelected(item: ConversationItem) = _inbox.update { s ->
        s.copy(selected = if (item.key in s.selected) s.selected - item.key else s.selected + item.key)
    }
    fun clearSelected() = _inbox.update { it.copy(selected = emptySet()) }
    fun selectAllShown() = _inbox.update { s -> s.copy(selected = s.items.filter { s.canWrite(it.mailbox.id) }.map { it.key }.toSet()) }

    /** One operation on every ticked conversation (they go through the same outbox as a single change); one notice for the lot. */
    fun bulk(op: MailOp) {
        val s = _inbox.value
        val picked = s.items.filter { it.key in s.selected }
        if (picked.isEmpty()) return
        scope.launch {
            var done = 0; var denied = 0
            gate.withLock {
                for (it in picked) when (repo.act(it, op)) {
                    ActResult.NOT_ALLOWED -> denied++
                    ActResult.NOTHING_TO_DO -> Unit
                    else -> done++
                }
                _inbox.update { st -> st.copy(selected = emptySet()) }
                _notice.value = if (done > 0) MailNotice.Bulk(picked, op, done) else if (denied > 0) MailNotice.NoWrite else null
                refreshListLocal()
            }
            refresh()
        }
    }

    private fun showLocal() {
        val s = _inbox.value
        val r = repo.localInbox(s.filter)
        _inbox.update { it.copy(items = r.items.distinctBy { i -> i.key }, offline = false, loading = false) }
        counters()
    }

    private fun counters() = _inbox.update {
        it.copy(pending = repo.pendingCount() + messageQueue.pendingCount, failures = repo.failures(), snoozed = repo.snoozed().size, cacheSize = repo.cacheSize(), stats = repo.cache.stats())
    }

    // ── conversation ────────────────────────────────────────────────────────────

    private var readJob: Job? = null

    /** The switches only the person turns on; [confirm][MailboxFlags.confirm] is the one call that reaches the server. */
    val flags = MailboxFlags(repo.backend) { refresh() }

    fun open(item: ConversationItem) {
        readJob?.cancel()
        _thread.value = ThreadState(item)
        scope.launch {
            gate.withLock {
                val cached = repo.cache.messages(item.mailbox.id, item.cid)
                if (cached.isNotEmpty()) _thread.value = ThreadState(item, withQueue(item, cached), loading = true)
                val r = repo.conversation(item.mailbox.id, item.cid)
                if (_thread.value?.item?.key == item.key) _thread.value = ThreadState(item, withQueue(item, r.messages), loading = false, offline = r.fromCache, error = r.error)
            }
            scheduleRead(item)
        }
    }

    /** Reading a conversation for a moment marks it read (setting on, mailbox writable); with no notice (opening a message means it is read; the person can mark it unread again). Never when the person left first. */
    private fun scheduleRead(item: ConversationItem) {
        if (!item.isUnread || !_inbox.value.markReadOnOpen || !repo.canWrite(item.mailbox.id)) return
        readJob = scope.launch {
            delay(readDelayMs)
            if (_thread.value?.item?.key != item.key || !repo.canWrite(item.mailbox.id)) return@launch
            act(item, MailOp.READ, silent = true)
        }
    }

    /** A conversation named only by ids (a notification's link): shown at once as a bare row, filled by the same load as any other.
     *  The bare row is not «unread», so opening it never queues a read change with an unknown last message id (the notification has its own Mark read). */
    fun openById(mailbox: String, cid: String) = open(ConversationItem(cid = cid, mailbox = AccountChip(id = mailbox)))

    fun close() { readJob?.cancel(); _thread.value = null }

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

    private var messageOps = 0

    /**
     * Star / un-star / mark unread on single messages of the open conversation (the per-message menu). Online only: it goes straight to the server
     * and the messages on screen change when the server accepted it; [done] gets null on success or the error. Not allowed without the write switch.
     */
    fun actOnMessages(op: MailOp, messageIds: List<String>, onQueued: (() -> Unit)? = null, done: (MailError?) -> Unit = {}) {
        val t = _thread.value ?: return
        val mailbox = t.item.mailbox.id
        if (messageIds.isEmpty()) return
        if (!repo.canWrite(mailbox)) { _notice.value = MailNotice.NoWrite; done(MailError(MailErrorKind.REFUSED, "mail.write_off")); return }
        scope.launch {
            gate.withLock {
                // an older change on the same messages is still waiting: this one goes BEHIND it through the queue, so the server never sees them swapped
                if (onQueued != null && messageQueue.entries.value.any { it.state == QueueState.PENDING && it.mailbox == mailbox && it.ids.any { id -> id in messageIds } }) {
                    messageQueue.enqueue(mailbox, t.item.cid, op, messageIds)
                    patchFlags(t.item.key, messageIds, op)
                    val f = flushQueue(force = true)
                    counters()
                    val refused = f.failed.firstOrNull { it.mailOp == op && it.ids == messageIds }
                    if (refused != null) done(MailError(MailErrorKind.REFUSED, refused.code)) else if (messageQueue.pendingCount > 0) onQueued() else { refresh(force = false); done(null) }
                    return@withLock
                }
                val err = try {
                    val r = repo.backend.actions(mailbox, listOf(OutOp(op, messageIds)), "m-" + op.wire + "-" + (++messageOps) + "-" + messageIds.joinToString(",").hashCode().toUInt())
                    val ok = messageIds.filter { id -> r.failed.none { it.id == id } }
                    _thread.update { cur -> cur?.takeIf { it.item.key == t.item.key }?.copy(messages = cur.messages.map { m -> if (m.id in ok) m.copy(flags = flagsAfter(m.flags, op)) else m }) ?: cur }
                    if (r.failed.isNotEmpty() && ok.isEmpty()) MailError(MailErrorKind.REFUSED, r.failed.first().code.ifBlank { "mail.provider" }) else null
                } catch (e: MailError) {
                    // the network (or a busy server) is the only reason to wait: the change shows at once, goes out when the server answers, and can be cancelled
                    if (onQueued != null && e.retryable) {
                        messageQueue.enqueue(mailbox, t.item.cid, op, messageIds)
                        patchFlags(t.item.key, messageIds, op); counters(); onQueued(); return@withLock
                    }
                    e
                }
                if (err == null) refresh(force = false)
                done(err)
            }
        }
    }

    private fun patchFlags(threadKey: String, ids: List<String>, op: MailOp) =
        _thread.update { cur -> cur?.takeIf { it.item.key == threadKey }?.copy(messages = cur.messages.map { m -> if (m.id in ids) m.copy(flags = flagsAfter(m.flags, op)) else m }) ?: cur }

    private fun patchOpen(cid: String, ids: List<String>, op: MailOp) {
        val t = _thread.value ?: return
        if (t.item.cid == cid) patchFlags(t.item.key, ids, op)
    }

    private fun revertFlags(cid: String, ids: List<String>, op: MailOp) = patchOpen(cid, ids, op.inverse)

    /** Sends what the message queue holds. What the server took is shown as done on the open thread (a retry after a refusal included); what it refused is taken back. */
    private suspend fun flushQueue(force: Boolean): QueueFlush {
        val f = messageQueue.flush(force)
        f.sent.forEach { e -> e.mailOp?.let { patchOpen(e.cid, e.ids, it) } }
        f.failed.forEach { e -> e.mailOp?.let { revertFlags(e.cid, e.ids, it) } }
        return f
    }

    /** A conversation opened while changes to its messages are still waiting for the network shows them as made. */
    private fun withQueue(item: ConversationItem, messages: List<ThreadMessage>): List<ThreadMessage> {
        val waiting = messageQueue.entries.value.filter { it.state == QueueState.PENDING && it.mailbox == item.mailbox.id && it.cid == item.cid }
        if (waiting.isEmpty()) return messages
        return messages.map { m -> waiting.fold(m) { acc, e -> if (acc.id in e.ids) e.mailOp?.let { acc.copy(flags = flagsAfter(acc.flags, it)) } ?: acc else acc } }
    }

    /** The person cancels a queued (or refused) message change: it is taken out and the thread shows what the server still has. */
    fun cancelQueued(id: String) { val e = messageQueue.cancel(id) ?: return; e.mailOp?.let { revertFlags(e.cid, e.ids, it) }; counters() }

    /** Tries a waiting or refused change again now. */
    fun retryQueued(id: String) { messageQueue.retryNow(id); counters(); refresh() }

    /** The person has read that the server refused a change: it leaves the list (its local effect was already taken back). */
    fun dismissQueued(id: String) { messageQueue.dismiss(id); counters() }

    private fun flagsAfter(flags: List<String>, op: MailOp): List<String> = when (op) {
        MailOp.STAR -> (flags + "flagged").distinct(); MailOp.UNSTAR -> flags - "flagged"
        MailOp.READ -> (flags + "seen").distinct(); MailOp.UNREAD -> flags - "seen"
        else -> flags
    }

    /** Archive, star, read. Applied at once; the notice carries the undo. */
    fun act(item: ConversationItem, op: MailOp, silent: Boolean = false) {
        scope.launch {
            gate.withLock {
                when (repo.act(item, op)) {
                    ActResult.NOT_ALLOWED -> if (!silent) _notice.value = MailNotice.NoWrite
                    ActResult.NOTHING_TO_DO -> Unit
                    else -> { if (!silent) _notice.value = MailNotice.Done(item, op); refreshListLocal() }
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
            is MailNotice.Bulk -> { _notice.value = null; n.items.forEach { act(it, n.op.inverse) } }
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
        if (repo.onlineOnly(_inbox.value.filter)) { counters(); return }       // an online list is not rebuilt from the cache: the refresh after the change reads it again
        _inbox.update { s -> s.copy(items = repo.localInbox(s.filter, limit = maxOf(50, s.items.size)).items) }
        counters()
    }

    // ── search ──────────────────────────────────────────────────────────────────

    /** [everywhere] false = only where the drawer is (the account, and its folder when one is open); true = all the person's accounts. */
    fun runSearch(q: String, everywhere: Boolean = false) {
        if (q.isBlank()) { _search.value = SearchState(); return }
        _search.value = SearchState(query = q, loading = true, everywhere = everywhere)
        scope.launch {
            gate.withLock {
                val f = _inbox.value.filter
                val r = repo.search(q, if (everywhere) emptyList() else f.accounts, container = if (everywhere) null else f.container)
                if (_search.value.query == q) _search.value = SearchState(q, r.items, loading = false, offline = r.fromCache, nextCursor = r.nextCursor, error = r.error, skipped = r.skipped, everywhere = everywhere)
            }
        }
    }

    fun moreSearch() {
        val s = _search.value; val cursor = s.nextCursor ?: return
        scope.launch {
            gate.withLock {
                val f = _inbox.value.filter
                val r = repo.search(s.query, if (s.everywhere) emptyList() else f.accounts, cursor, container = if (s.everywhere) null else f.container)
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
                val prefs = listOf("swipe_right", "swipe_left", "assist_tone", "mark_read_on_open", MessageOpQueue.KEY).associateWith { repo.cache.setting(it) }
                repo.cache.clear()
                keep.forEach(repo.cache::enqueue); snz.forEach(repo.cache::snooze); repo.cache.putSetting("cache_size", size.name)
                prefs.forEach { (k, v) -> if (v != null) repo.cache.putSetting(k, v) }
                _inbox.update { it.copy(items = emptyList()) }
                counters()
            }
            refresh()
        }
    }
}
