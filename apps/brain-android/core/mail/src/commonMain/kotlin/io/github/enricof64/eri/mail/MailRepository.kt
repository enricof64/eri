// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CancellationException
import kotlin.random.Random

/** A list answered by the server ([fromCache] false) or, when it could not be reached, by the offline copy ([error] says why). */
data class InboxResult(
    val items: List<ConversationItem>,
    val nextCursor: String? = null,
    val fromCache: Boolean = false,
    val error: MailError? = null,
    val accounts: List<AccountState> = emptyList(),
)

data class ThreadResult(val messages: List<ThreadMessage>, val fromCache: Boolean = false, val error: MailError? = null)

data class SearchResult(val items: List<ConversationItem>, val nextCursor: String? = null, val fromCache: Boolean = false, val error: MailError? = null, val skipped: List<SkippedMailbox> = emptyList())

/** A queued change the server refused for good: it was rolled back on the phone and [code] says why (`mail.write_off`, ...). */
data class RolledBack(val entry: OutboxEntry, val code: String)

data class FlushReport(val sent: Int = 0, val rolledBack: List<RolledBack> = emptyList(), val stillQueued: Int = 0, val authFailed: Boolean = false)

data class SyncReport(val flush: FlushReport, val refreshed: Boolean, val evicted: Int, val woken: Int, val error: MailError? = null)

data class FolderResult(val folders: List<FolderInfo>, val error: MailError? = null)

/** What [MailRepository.act] did with a request. */
enum class ActResult { QUEUED, CANCELLED_PENDING, NOTHING_TO_DO, NOT_ALLOWED }

/**
 * The phone's mail logic over a [MailBackend] and a [MailCache]: the unified inbox with an offline fallback, conversations with their bodies,
 * search (the server's, or a scan of the cache offline), archive / star / read through an outbox that survives restarts, the device snooze,
 * and the size policy of the cache. It never talks to a mail provider: the server is the only source.
 */
class MailRepository(
    val backend: MailBackend,
    val cache: MailCache,
    private val nowMs: () -> Long,
    private val newId: () -> String = { Random.nextLong().toULong().toString(16).padStart(16, '0') },
) {
    private var boxes: Map<String, MailboxInfo> = emptyMap()

    // ── mailboxes ───────────────────────────────────────────────────────────────

    /** The person's mailboxes, from the server (remembering which accept writes, for the offline case). */
    suspend fun mailboxes(): List<MailboxInfo> {
        val list = backend.mailboxes()
        boxes = list.associateBy { it.id }
        list.forEach { cache.putSetting("write:${it.id}", if (it.canWrite) "1" else "0") }
        return list
    }

    /** Whether archive / star / read can reach [mailbox]: the server's last word, remembered between runs. Unknown = no. */
    fun canWrite(mailbox: String): Boolean = boxes[mailbox]?.canWrite ?: (cache.setting("write:$mailbox") == "1")

    /** A folder or an agent's mailbox: read online, never from the offline Inbox. */
    fun onlineOnly(filter: InboxFilter): Boolean = online(filter)

    private fun isAgent(mailbox: String): Boolean = boxes[mailbox]?.isAgent == true

    /** The mailboxes of AI agents have no unified inbox row and no offline copy: they are read online through their own route. */
    private fun online(filter: InboxFilter): Boolean = filter.isFolder || filter.accounts.size == 1 && isAgent(filter.accounts[0])

    // ── folders ─────────────────────────────────────────────────────────────────

    private val folderMemo = HashMap<String, List<FolderInfo>>()

    /** The folders of [mailbox] with their counts; the last answer when the server cannot be reached (empty before any). */
    suspend fun folders(mailbox: String): FolderResult = try {
        val f = backend.folders(mailbox); folderMemo[mailbox] = f; FolderResult(f)
    } catch (e: MailError) { FolderResult(folderMemo[mailbox].orEmpty(), e) }

    /** The optional server pieces (contacts, AI assist); everything off when the server cannot say. */
    suspend fun features(): MailFeatures {
        val f = try { backend.features() } catch (e: MailError) { return MailFeatures() }
        val ai = try { backend.aiFeatures() } catch (e: MailError) { AiFeatures() }
        return f.copy(aiReplies = f.aiReplies || ai.replies, aiAsk = f.aiAsk || ai.ask, aiExtract = f.aiExtract || ai.extract, aiTranslate = f.aiTranslate || ai.translate, aiFinanceOrder = f.aiFinanceOrder || ai.financeOrder)
    }

    /** A folder or an agent's mailbox, read online: nothing of it is folded into the offline Inbox. */
    private suspend fun browse(filter: InboxFilter, cursor: String?, limit: Int): InboxResult {
        val acc = filter.accounts.singleOrNull() ?: return InboxResult(emptyList())
        return try {
            val page = if (isAgent(acc)) backend.boxMessages(acc, filter.container, cursor, limit) else backend.inbox(filter, cursor, limit)
            val items = oneRowPerThread(page.items).filter { (!filter.unreadOnly || it.isUnread) && (!filter.starredOnly || it.starred) }
            InboxResult(items, page.nextCursor, accounts = page.accounts)
        } catch (e: MailError) { InboxResult(emptyList(), cursor, fromCache = true, error = e)
        } catch (e: CancellationException) { throw e
        } catch (e: Exception) { InboxResult(emptyList(), cursor, fromCache = true, error = MailError(MailErrorKind.SERVER, "bad_answer", "unexpected answer", e)) }
    }

    /**
     * An agent's mailbox (and a folder) lists MESSAGES, so a thread with several messages comes back as several rows with the same thread id. The list
     * is keyed by mailbox and thread: a repeated key makes the lazy list throw. One row per thread, the newest (the first) standing for it, with the
     * count of its messages and any unread or starred one showing.
     */
    internal fun oneRowPerThread(rows: List<ConversationItem>): List<ConversationItem> {
        val out = LinkedHashMap<String, ConversationItem>()
        for (r in rows) {
            val first = out[r.key]
            out[r.key] = if (first == null) r else first.copy(count = first.count + r.count, unread = first.unread + r.unread, starred = first.starred || r.starred,
                hasAtt = first.hasAtt || r.hasAtt, firstDate = r.firstDate.ifBlank { first.firstDate },
                participants = (first.participants + r.participants).distinct())
        }
        return out.values.toList()
    }

    // ── inbox ───────────────────────────────────────────────────────────────────

    /** The first page of the unified inbox from the server, folded into the cache; the offline copy when the server cannot be reached. */
    suspend fun refreshInbox(filter: InboxFilter, limit: Int = 50): InboxResult {
        if (online(filter)) return browse(filter, null, limit)
        val page = try { backend.inbox(filter, null, limit) } catch (e: MailError) { return localInbox(filter, limit, e) }
        val items = fold(page.items)
        val plain = !filter.unreadOnly && !filter.starredOnly && filter.view == null
        if (plain) {
            val scope = filter.accounts.toSet().ifEmpty { page.accounts.filter { it.included }.map { it.id }.toSet() }
            val oldest = if (page.nextCursor != null) page.items.minOfOrNull { MailDates.epochMs(it.date) ?: 0L } else null
            cache.reconcileInbox(scope, page.items.map { it.key }.toSet(), oldest, pendingKeys())
        }
        return InboxResult(visible(items, filter), page.nextCursor, accounts = page.accounts)
    }

    /** The next page after [cursor]. A failure keeps what is on screen: the caller gets the error and no items. */
    suspend fun moreInbox(filter: InboxFilter, cursor: String, limit: Int = 50): InboxResult {
        if (online(filter)) return browse(filter, cursor, limit)
        val page = try { backend.inbox(filter, cursor, limit) } catch (e: MailError) { return InboxResult(emptyList(), cursor, fromCache = true, error = e) }
        return InboxResult(visible(fold(page.items), filter), page.nextCursor, accounts = page.accounts)
    }

    /** What the offline copy shows for [filter]: newest first, the pending changes and the device snoozes already applied. */
    fun localInbox(filter: InboxFilter, limit: Int = 50, error: MailError? = null): InboxResult {
        if (online(filter)) return InboxResult(emptyList(), fromCache = true, error = error)
        val now = nowMs()
        val out = ArrayList<ConversationItem>()
        var before: Long? = null
        while (out.size < limit) {
            val chunk = cache.inbox(filter, now, before, 200)
            if (chunk.isEmpty()) break
            out += visible(chunk, filter)
            before = MailDates.epochMs(chunk.last().date) ?: break
            if (chunk.size < 200) break
        }
        return InboxResult(out.take(limit), null, fromCache = true, error = error)
    }

    /** Puts the server's items into the cache with the not-yet-sent changes laid over them, and returns them like that. */
    private fun fold(items: List<ConversationItem>): List<ConversationItem> {
        val pending = cache.outbox().filter { !it.failed }.groupBy { "${it.mailbox}|${it.cid}" }
        val out = items.map { c -> pending[c.key]?.fold(c) { acc, e -> applyLocal(acc, e.op) } ?: c }
        cache.putConversations(out)
        return out
    }

    private fun pendingKeys(): Set<String> = cache.outbox().filter { !it.failed }.map { "${it.mailbox}|${it.cid}" }.toSet()

    /** The items that belong in the list: in the Inbox, not snoozed (by the server or by this device), matching the smart view. */
    private fun visible(items: List<ConversationItem>, filter: InboxFilter): List<ConversationItem> {
        val now = nowMs()
        val snoozed = cache.snoozes().filter { it.untilMs > now }.map { it.key }.toSet()
        return items.filter { it.inInbox && it.key !in snoozed }
            .filter { (MailDates.epochMs(it.snoozedUntil) ?: 0L) <= now }
            .filter { !filter.unreadOnly || it.isUnread }
            .filter { !filter.starredOnly || it.starred }
            .filter { filter.accounts.isEmpty() || it.mailbox.id in filter.accounts }
            .filter { v -> when (filter.view) { null -> true; "needs_reply" -> v.needsReply; "attachments" -> v.hasAtt; "unread" -> v.isUnread; else -> v.category == filter.view } }
    }

    // ── conversation ────────────────────────────────────────────────────────────

    /**
     * The messages of a conversation with their text: the server's list, then the body of the newest [bodies] messages that the cache does
     * not already hold. Offline: what the cache has (bodies of the conversations opened before).
     */
    suspend fun conversation(mailbox: String, cid: String, bodies: Int = 4): ThreadResult {
        val cached = cache.messages(mailbox, cid)
        val have = cached.filter { it.text != null }.associateBy { it.id }
        val listed = try { if (isAgent(mailbox)) backend.boxThread(mailbox, cid).messages else backend.conversation(mailbox, cid).messages } catch (e: MailError) { return ThreadResult(cached, fromCache = true, error = e) }
        var error: MailError? = null
        val wanted = listed.takeLast(bodies).map { it.id }.toSet()
        val full = ArrayList<ThreadMessage>()
        for (m in listed) {
            val keep = have[m.id]
            full += when {
                keep != null -> m.copy(text = keep.text, hasHtml = keep.hasHtml || m.hasHtml)
                m.id in wanted && error == null -> try { backend.message(mailbox, m.id).let { b -> m.copy(text = b.text ?: "", attachments = b.attachments.ifEmpty { m.attachments }, hasHtml = b.hasHtml || m.hasHtml) } } catch (e: MailError) { error = e; m }
                else -> m
            }
        }
        cache.putMessages(mailbox, cid, full)
        return ThreadResult(full, error = error)
    }

    /** The body of one message of a conversation whose body was not loaded yet (a collapsed older message the person opens). */
    suspend fun body(mailbox: String, cid: String, id: String): ThreadMessage? {
        val b = try { backend.message(mailbox, id) } catch (e: MailError) { return null }
        val all = cache.messages(mailbox, cid).map { if (it.id == id) it.copy(text = b.text ?: "", hasHtml = b.hasHtml || it.hasHtml) else it }
        if (all.isNotEmpty()) cache.putMessages(mailbox, cid, all)
        return b
    }

    // ── search ──────────────────────────────────────────────────────────────────

    /** The server's search (all mailboxes, newest first); when the server cannot be reached, a scan of what this phone holds. */
    suspend fun search(q: String, accounts: List<String> = emptyList(), cursor: String? = null, container: String? = null): SearchResult {
        if (q.isBlank()) return SearchResult(emptyList())
        return try {
            val p = backend.search(q, accounts, cursor, container = container)
            SearchResult(p.items, p.nextCursor, skipped = p.skipped)
        } catch (e: MailError) {
            if (!e.retryable) SearchResult(emptyList(), error = e) else SearchResult(MailLocalSearch.run(cache.searchable(), q, accounts), fromCache = true, error = e)
        }
    }

    // ── actions and the outbox ──────────────────────────────────────────────────

    /**
     * Applies [op] to [item] on the phone at once and queues it for the server. The opposite of a change still waiting cancels both
     * (star then un-star offline sends nothing). Refused with [ActResult.NOT_ALLOWED] when the mailbox does not take writes.
     */
    fun act(item: ConversationItem, op: MailOp): ActResult {
        if (!canWrite(item.mailbox.id)) return ActResult.NOT_ALLOWED
        val current = cache.conversation(item.mailbox.id, item.cid) ?: item
        val pending = cache.outbox().filter { !it.failed && it.mailbox == item.mailbox.id && it.cid == item.cid }
        if (applyLocal(current, op) == current && pending.none { it.op == op.inverse }) return ActResult.NOTHING_TO_DO
        cache.putConversations(listOf(applyLocal(current, op)))
        val cancels = pending.firstOrNull { it.op == op.inverse }
        if (cancels != null) { cache.removeOutbox(cancels.id); return ActResult.CANCELLED_PENDING }
        if (pending.any { it.op == op }) return ActResult.NOTHING_TO_DO
        cache.enqueue(OutboxEntry(newId(), item.mailbox.id, item.cid, current.lastId, op, nowMs()))
        return ActResult.QUEUED
    }

    fun pendingCount(): Int = cache.outbox().count { !it.failed }
    fun failures(): List<OutboxEntry> = cache.outbox().filter { it.failed }
    fun dismissFailures() { failures().forEach { cache.removeOutbox(it.id) } }

    /**
     * Sends what is due. A refusal rolls the change back on the phone and keeps a failed entry for the person to read; a network error
     * retries later. [force] ignores the waiting time of earlier failures: the person pulled to refresh, or the network just came back.
     */
    suspend fun flushOutbox(force: Boolean = false): FlushReport {
        val now = nowMs()
        val due = cache.outbox().filter { !it.failed && (force || it.nextTryMs <= now) }
        var sent = 0
        val rolled = ArrayList<RolledBack>()
        for ((mailbox, entries) in due.groupBy { it.mailbox }) {
            for (batch in entries.chunked(MAX_OPS)) {
                val resolved = LinkedHashMap<OutboxEntry, List<String>>()
                var stop = false
                for (e in batch) {
                    try { resolved[e] = idsOf(e) }
                    catch (err: MailError) {
                        when {
                            err.kind == MailErrorKind.AUTH -> return FlushReport(sent, rolled, cache.outbox().count { !it.failed }, authFailed = true)
                            err.kind == MailErrorKind.NOT_FOUND -> rolled += rollback(e, err.code)
                            else -> { retryLater(e); stop = err.kind == MailErrorKind.NETWORK }
                        }
                    }
                }
                if (resolved.isEmpty()) { if (stop) break else continue }
                val key = "o-" + fnv(resolved.keys.joinToString(",") { it.id + "." + it.attempts })
                try {
                    val res = backend.actions(mailbox, resolved.map { (e, ids) -> OutOp(e.op, ids) }, key)
                    val bad = res.failed.associate { it.id to it.code }
                    for ((e, ids) in resolved) {
                        val allFailed = ids.isNotEmpty() && ids.all { it in bad }
                        if (allFailed) rolled += rollback(e, bad[ids.first()].orEmpty().ifBlank { "mail.provider" })
                        else { cache.removeOutbox(e.id); sent++ }
                    }
                } catch (err: MailError) {
                    when {
                        err.kind == MailErrorKind.AUTH -> return FlushReport(sent, rolled, cache.outbox().count { !it.failed }, authFailed = true)
                        err.retryable || err.code == "mail.idempotency_mismatch" -> { resolved.keys.forEach(::retryLater); if (err.kind == MailErrorKind.NETWORK) break }
                        else -> resolved.keys.forEach { rolled += rollback(it, err.code) }
                    }
                }
            }
        }
        return FlushReport(sent, rolled, cache.outbox().count { !it.failed })
    }

    /** The ids of the messages the change applies to: the cached conversation, else the server's list, else (a conversation that cannot be listed) its newest message. */
    private suspend fun idsOf(e: OutboxEntry): List<String> {
        val cached = cache.messages(e.mailbox, e.cid).map { it.id }
        val count = cache.conversation(e.mailbox, e.cid)?.count ?: 1
        if (cached.isNotEmpty() && cached.size >= count) return cached.take(MAX_IDS)
        val listed = backend.conversation(e.mailbox, e.cid).messages.map { it.id }
        return listed.ifEmpty { listOf(e.lastId) }.takeLast(MAX_IDS)
    }

    private fun retryLater(e: OutboxEntry) {
        val attempts = e.attempts + 1
        cache.updateOutbox(e.copy(attempts = attempts, nextTryMs = nowMs() + backoffMs(attempts)))
    }

    private fun rollback(e: OutboxEntry, code: String): RolledBack {
        cache.conversation(e.mailbox, e.cid)?.let { cache.putConversations(listOf(applyLocal(it, e.op.inverse))) }
        cache.updateOutbox(e.copy(failedCode = code))
        return RolledBack(e, code)
    }

    // ── device snooze ───────────────────────────────────────────────────────────

    /** Hides [item] from the inbox on this phone until [untilMs]. The server has no snooze to set (M5): nothing is sent, other devices keep showing it. */
    fun snooze(item: ConversationItem, untilMs: Long) = cache.snooze(DeviceSnooze(item.mailbox.id, item.cid, untilMs))
    fun unsnooze(mailbox: String, cid: String) = cache.unsnooze(mailbox, cid)
    fun snoozed(): List<DeviceSnooze> = cache.snoozes()

    /** Brings back what is due: it is simply shown again, in its place by date. Returns how many came back. */
    fun wakeDue(): Int {
        val now = nowMs()
        val due = cache.snoozes().filter { it.untilMs <= now }
        due.forEach { cache.unsnooze(it.mailbox, it.cid) }
        return due.size
    }

    // ── size policy and sync ────────────────────────────────────────────────────

    fun cacheSize(): CacheSize = CacheSize.of(cache.setting(SIZE_KEY))
    fun setCacheSize(size: CacheSize): Int { cache.putSetting(SIZE_KEY, size.name); return cache.evict(size, nowMs()) }

    /** One round: send the outbox, refresh the first page when the server says something moved (always on the first run), wake snoozes, trim the cache. */
    suspend fun sync(filter: InboxFilter = InboxFilter()): SyncReport {
        val flush = flushOutbox()
        var refreshed = false
        var error: MailError? = null
        try {
            val list = mailboxes()
            var dirty = cache.setting(SYNCED_KEY) != "1"
            for (b in list.filter { it.mode != "live" && (filter.accounts.isEmpty() || it.id in filter.accounts) }) {
                val have = cache.setting("chg:${b.id}")?.toLongOrNull()
                val ch = backend.changes(b.id, have ?: 0L)
                if (have == null || ch.changed || ch.reset) dirty = true
                cache.putSetting("chg:${b.id}", ch.cursor.toString())
            }
            if (dirty || list.any { it.mode == "live" }) {
                val r = refreshInbox(filter, 100)
                if (r.error == null) { refreshed = true; cache.putSetting(SYNCED_KEY, "1") } else error = r.error
            }
        } catch (e: MailError) { error = e }
        return SyncReport(flush, refreshed, cache.evict(cacheSize(), nowMs()), wakeDue(), error)
    }

    companion object {
        const val MAX_OPS = 20
        const val MAX_IDS = 200
        private const val SIZE_KEY = "cache_size"
        private const val SYNCED_KEY = "synced"

        /** 30 s, 2 min, 10 min, 1 h, then every hour. */
        fun backoffMs(attempts: Int): Long = when (attempts) { 1 -> 30_000L; 2 -> 120_000L; 3 -> 600_000L; else -> 3_600_000L }

        /** The conversation as it looks once [op] is applied (what the phone shows before the server answers). */
        fun applyLocal(c: ConversationItem, op: MailOp): ConversationItem = when (op) {
            MailOp.ARCHIVE -> c.copy(labels = c.labels - ConversationItem.INBOX)
            MailOp.UNARCHIVE -> if (c.inInbox) c else c.copy(labels = c.labels + ConversationItem.INBOX)
            MailOp.READ -> c.copy(unread = 0)
            MailOp.UNREAD -> if (c.unread > 0) c else c.copy(unread = 1)
            MailOp.STAR -> c.copy(starred = true)
            MailOp.UNSTAR -> c.copy(starred = false)
            MailOp.TRASH, MailOp.SPAM -> c.copy(labels = c.labels - ConversationItem.INBOX)
            MailOp.RESTORE, MailOp.NOT_SPAM -> if (c.inInbox) c else c.copy(labels = c.labels + ConversationItem.INBOX)
        }

        private fun fnv(s: String): String {
            var h = 0xcbf29ce484222325uL
            for (b in s.encodeToByteArray()) { h = (h xor b.toULong()) * 0x100000001b3uL }
            return h.toString(16)
        }
    }
}
