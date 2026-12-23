// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/**
 * How much mail the phone keeps (a per-device setting, roadmap decision 6): the conversations of the last [windowDays] days PLUS the
 * newest [keepNewest] whatever their age, never more than [cap]. [windowDays] null = everything the server has, as far as [cap] allows.
 */
enum class CacheSize(val windowDays: Int?, val keepNewest: Int, val cap: Int) {
    RECENT(30, 500, 5_000),
    MONTHS_3(90, 500, 20_000),
    MONTHS_12(365, 500, 60_000),
    EVERYTHING(null, 500, 200_000);

    companion object {
        val DEFAULT = RECENT
        fun of(name: String?): CacheSize = entries.firstOrNull { it.name == name } ?: DEFAULT
    }
}

/** A queued change of one conversation, waiting for the network. Message ids are resolved when it is sent, so it can be queued offline. */
data class OutboxEntry(
    val id: String,
    val mailbox: String,
    val cid: String,
    /** The newest message of the conversation when the person acted: the fallback when the conversation cannot be listed. */
    val lastId: String,
    val op: MailOp,
    val createdMs: Long,
    val attempts: Int = 0,
    val nextTryMs: Long = 0,
    /** Null = still to send; set = the server refused it for good (the code), shown to the person until dismissed. */
    val failedCode: String? = null,
) {
    val failed: Boolean get() = failedCode != null
}

/** The phone's own snooze: the conversation leaves the inbox on this device until [untilMs]. The server has no snooze to set yet (M5). */
data class DeviceSnooze(val mailbox: String, val cid: String, val untilMs: Long) {
    val key: String get() = "$mailbox|$cid"
}

data class CacheStats(val conversations: Int, val messages: Int)

/**
 * The offline copy of one profile: conversations, the bodies of the ones opened, the outbox and the device snoozes. Everything with mail
 * text is sealed on disk (see [SqlMailCache]). A disposable copy of the server: it can be cleared at any time and refills.
 * Implementations are used from one coroutine at a time per profile.
 */
interface MailCache {
    fun putConversations(items: List<ConversationItem>)
    fun conversation(mailbox: String, cid: String): ConversationItem?

    /** Conversations in the Inbox, newest first, older than [beforeMs] when given, narrowed by the account / unread / starred parts of [filter]. Device snoozes still running at [nowMs] are left out. */
    fun inbox(filter: InboxFilter, nowMs: Long, beforeMs: Long?, limit: Int): List<ConversationItem>

    /** After a first-page refresh: Inbox conversations newer than [newerThanMs] (all when null) of [mailboxes] that the server no longer lists are no longer in the Inbox, unless they are in [keep]. */
    fun reconcileInbox(mailboxes: Set<String>, seen: Set<String>, newerThanMs: Long?, keep: Set<String>)

    fun putMessages(mailbox: String, cid: String, messages: List<ThreadMessage>)
    fun messages(mailbox: String, cid: String): List<ThreadMessage>

    /** Every conversation with the text of the messages opened so far: what offline search scans (in memory, the disk holds no plain text). */
    fun searchable(): List<Pair<ConversationItem, String>>

    fun enqueue(entry: OutboxEntry)
    /** In the order they were queued. */
    fun outbox(): List<OutboxEntry>
    fun updateOutbox(entry: OutboxEntry)
    fun removeOutbox(id: String)

    fun snooze(s: DeviceSnooze)
    fun snoozes(): List<DeviceSnooze>
    fun unsnooze(mailbox: String, cid: String)

    /** Applies [size]: drops the conversations (and their messages) that fall outside it. Returns how many conversations went. */
    fun evict(size: CacheSize, nowMs: Long): Int
    fun stats(): CacheStats
    fun setting(key: String): String?
    fun putSetting(key: String, value: String?)
    /** Everything, outbox and snoozes included (sign-out, or «clear the copy»). */
    fun clear()
}

/** Which of ([key], dateMs) fall outside [size] at [nowMs]; shared by every [MailCache] so the policy has one definition. */
internal fun evictionVictims(rows: List<Pair<String, Long>>, size: CacheSize, nowMs: Long): Set<String> {
    val newestFirst = rows.sortedByDescending { it.second }
    val cutoff = size.windowDays?.let { nowMs - it * MailDates.DAY_MS }
    return newestFirst.withIndex().filter { (i, r) ->
        i >= size.cap || (cutoff != null && i >= size.keepNewest && r.second < cutoff)
    }.map { it.value.first }.toSet()
}

/** A [MailCache] in memory: the demo, the tests, and a host that does not persist. */
class MemoryMailCache : MailCache {
    private val convs = LinkedHashMap<String, ConversationItem>()
    private val msgs = LinkedHashMap<String, List<ThreadMessage>>()
    private val box = ArrayList<OutboxEntry>()
    private val snz = LinkedHashMap<String, DeviceSnooze>()
    private val settings = HashMap<String, String>()

    private fun ConversationItem.ms() = MailDates.epochMs(date) ?: 0L

    override fun putConversations(items: List<ConversationItem>) { items.forEach { convs[it.key] = it } }
    override fun conversation(mailbox: String, cid: String) = convs["$mailbox|$cid"]

    override fun inbox(filter: InboxFilter, nowMs: Long, beforeMs: Long?, limit: Int): List<ConversationItem> =
        convs.values.filter { it.inInbox }
            .filter { filter.accounts.isEmpty() || it.mailbox.id in filter.accounts }
            .filter { !filter.unreadOnly || it.isUnread }
            .filter { !filter.starredOnly || it.starred }
            .filter { s -> snz[s.key]?.let { it.untilMs <= nowMs } ?: true }
            .filter { beforeMs == null || it.ms() < beforeMs }
            .sortedByDescending { it.ms() }.take(limit)

    override fun reconcileInbox(mailboxes: Set<String>, seen: Set<String>, newerThanMs: Long?, keep: Set<String>) {
        for ((k, c) in convs.toList()) {
            if (c.mailbox.id in mailboxes && c.inInbox && k !in seen && k !in keep && (newerThanMs == null || c.ms() >= newerThanMs)) {
                convs[k] = c.copy(labels = c.labels - ConversationItem.INBOX)
            }
        }
    }

    override fun putMessages(mailbox: String, cid: String, messages: List<ThreadMessage>) { msgs["$mailbox|$cid"] = messages }
    override fun messages(mailbox: String, cid: String) = msgs["$mailbox|$cid"].orEmpty()
    override fun searchable() = convs.values.map { it to msgs[it.key].orEmpty().joinToString("\n") { m -> m.text.orEmpty() } }

    override fun enqueue(entry: OutboxEntry) { box += entry }
    override fun outbox() = box.toList()
    override fun updateOutbox(entry: OutboxEntry) { val i = box.indexOfFirst { it.id == entry.id }; if (i >= 0) box[i] = entry }
    override fun removeOutbox(id: String) { box.removeAll { it.id == id } }

    override fun snooze(s: DeviceSnooze) { snz[s.key] = s }
    override fun snoozes() = snz.values.toList()
    override fun unsnooze(mailbox: String, cid: String) { snz.remove("$mailbox|$cid") }

    override fun evict(size: CacheSize, nowMs: Long): Int {
        val gone = evictionVictims(convs.values.map { it.key to it.ms() }, size, nowMs)
        gone.forEach { convs.remove(it); msgs.remove(it) }
        return gone.size
    }

    override fun stats() = CacheStats(convs.size, msgs.values.sumOf { it.size })
    override fun setting(key: String) = settings[key]
    override fun putSetting(key: String, value: String?) { if (value == null) settings.remove(key) else settings[key] = value }
    override fun clear() { convs.clear(); msgs.clear(); box.clear(); snz.clear(); settings.clear() }
}
