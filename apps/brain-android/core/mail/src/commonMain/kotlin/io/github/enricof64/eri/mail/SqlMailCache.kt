// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.store.DbSchema
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.longOrNull
import io.github.enricof64.eri.store.stringOrNull
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

/**
 * The on-device database of ERI Mail, version 1. Everything that is mail text (subject, snippet, sender, body, the ids of the messages
 * of an outbox entry) lives ONLY inside a `json` / `payload` column that is a [PayloadCipher] box (AES-GCM under a key that never leaves
 * the Android Keystore / iOS Keychain), with the row key as associated data, so a ciphertext copied onto another row does not open.
 * The clear columns are what the list needs to be walked without decrypting everything: the mailbox id, the conversation's date as a
 * number, and three booleans (in Inbox, unread, starred). There is NO full-text index on disk: offline search decrypts the bounded cache
 * and scans it in memory ([searchable]).
 *
 * A disposable cache of the server: a schema change drops it. The hosts keep the file out of every backup and delete file and key on
 * sign-out. Nothing here logs a row.
 */
object MailSchema : DbSchema {
    override val version = 1
    const val FILE_SUFFIX = ".mail1.db"

    override fun create(db: SqlDb) {
        db.execute("CREATE TABLE conv (key TEXT PRIMARY KEY NOT NULL, mailbox TEXT NOT NULL, date_ms INTEGER NOT NULL, in_inbox INTEGER NOT NULL, unread INTEGER NOT NULL, starred INTEGER NOT NULL, json TEXT NOT NULL)")
        db.execute("CREATE INDEX conv_by_date ON conv (in_inbox, date_ms DESC)")
        db.execute("CREATE TABLE msg (key TEXT PRIMARY KEY NOT NULL, ckey TEXT NOT NULL, date_ms INTEGER NOT NULL, json TEXT NOT NULL)")
        db.execute("CREATE INDEX msg_by_conv ON msg (ckey, date_ms)")
        db.execute("CREATE TABLE outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, mailbox TEXT NOT NULL, op TEXT NOT NULL, created_ms INTEGER NOT NULL, attempts INTEGER NOT NULL, next_try_ms INTEGER NOT NULL, failed_code TEXT, payload TEXT NOT NULL)")
        db.execute("CREATE TABLE snooze (key TEXT PRIMARY KEY NOT NULL, until_ms INTEGER NOT NULL, payload TEXT NOT NULL)")
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT)")
    }

    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) {
        for (t in listOf("conv", "msg", "outbox", "snooze", "meta")) db.execute("DROP TABLE IF EXISTS $t")
        create(db)
    }
}

@OptIn(ExperimentalEncodingApi::class)
class SqlMailCache(private val db: SqlDb, private val cipher: PayloadCipher) : MailCache {
    private fun seal(text: String, aad: String) = Base64.encode(cipher.encrypt(text.encodeToByteArray(), aad.encodeToByteArray()))
    /** Null when the box does not open (the key is gone, the row was tampered with): a miss, never an exception into a screen. */
    private fun open(box: String, aad: String): String? =
        runCatching { cipher.decrypt(Base64.decode(box), aad.encodeToByteArray())?.decodeToString() }.getOrNull()

    private fun conv(row: io.github.enricof64.eri.store.SqlRow): ConversationItem? =
        open(row.string("json"), "c|" + row.string("key"))?.let { runCatching { BrainJson.decodeFromString(ConversationItem.serializer(), it) }.getOrNull() }

    private fun ConversationItem.ms() = MailDates.epochMs(date) ?: 0L

    override fun putConversations(items: List<ConversationItem>) {
        if (items.isEmpty()) return
        db.transaction {
            for (c in items) {
                val sealed = runCatching { seal(BrainJson.encodeToString(ConversationItem.serializer(), c.copy(match = null)), "c|" + c.key) }.getOrNull() ?: continue
                db.execute(
                    "INSERT OR REPLACE INTO conv (key, mailbox, date_ms, in_inbox, unread, starred, json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    c.key, c.mailbox.id, c.ms(), c.inInbox, c.unread, c.starred, sealed,
                )
            }
        }
    }

    override fun conversation(mailbox: String, cid: String): ConversationItem? =
        db.query("SELECT key, json FROM conv WHERE key = ?", listOf("$mailbox|$cid")) { conv(it) }.firstOrNull()

    override fun inbox(filter: InboxFilter, nowMs: Long, beforeMs: Long?, limit: Int): List<ConversationItem> {
        val where = StringBuilder("in_inbox = 1")
        val args = ArrayList<String>()
        if (filter.accounts.isNotEmpty()) { where.append(" AND mailbox IN (" + filter.accounts.joinToString(",") { "?" } + ")"); args += filter.accounts }
        if (filter.unreadOnly) where.append(" AND unread > 0")
        if (filter.starredOnly) where.append(" AND starred = 1")
        where.append(" AND key NOT IN (SELECT key FROM snooze WHERE until_ms > ?)"); args += nowMs.toString()
        if (beforeMs != null) { where.append(" AND date_ms < ?"); args += beforeMs.toString() }
        return db.query("SELECT key, json FROM conv WHERE $where ORDER BY date_ms DESC LIMIT ${limit.coerceIn(1, 1000)}", args) { conv(it) }.filterNotNull()
    }

    override fun reconcileInbox(mailboxes: Set<String>, seen: Set<String>, newerThanMs: Long?, keep: Set<String>) {
        if (mailboxes.isEmpty()) return
        val rows = db.query(
            "SELECT key, json FROM conv WHERE in_inbox = 1 AND mailbox IN (" + mailboxes.joinToString(",") { "?" } + ")" + if (newerThanMs != null) " AND date_ms >= ?" else "",
            mailboxes.toList() + listOfNotNull(newerThanMs?.toString()),
        ) { it.string("key") to conv(it) }
        putConversations(rows.mapNotNull { (k, c) -> c?.takeIf { k !in seen && k !in keep } }.map { it.copy(labels = it.labels - ConversationItem.INBOX) })
    }

    override fun putMessages(mailbox: String, cid: String, messages: List<ThreadMessage>) = db.transaction {
        val ckey = "$mailbox|$cid"
        db.execute("DELETE FROM msg WHERE ckey = ?", ckey)
        for (m in messages) {
            val key = "$mailbox|${m.id}"
            val sealed = runCatching { seal(BrainJson.encodeToString(ThreadMessage.serializer(), m), "m|$key") }.getOrNull() ?: continue
            db.execute("INSERT OR REPLACE INTO msg (key, ckey, date_ms, json) VALUES (?, ?, ?, ?)", key, ckey, MailDates.epochMs(m.date) ?: 0L, sealed)
        }
    }

    private fun msg(row: io.github.enricof64.eri.store.SqlRow): ThreadMessage? =
        open(row.string("json"), "m|" + row.string("key"))?.let { runCatching { BrainJson.decodeFromString(ThreadMessage.serializer(), it) }.getOrNull() }

    override fun messages(mailbox: String, cid: String): List<ThreadMessage> =
        db.query("SELECT key, json FROM msg WHERE ckey = ? ORDER BY date_ms ASC", listOf("$mailbox|$cid")) { msg(it) }.filterNotNull()

    override fun searchable(): List<Pair<ConversationItem, String>> {
        val text = HashMap<String, StringBuilder>()
        db.query("SELECT key, ckey, json FROM msg ORDER BY date_ms ASC") { r -> r.string("ckey") to msg(r) }.forEach { (ckey, m) ->
            m?.text?.let { text.getOrPut(ckey) { StringBuilder() }.append(it).append('\n') }
        }
        return db.query("SELECT key, json FROM conv ORDER BY date_ms DESC") { conv(it) }.filterNotNull().map { it to text[it.key]?.toString().orEmpty() }
    }

    private fun payload(e: OutboxEntry) = seal("${e.cid}\n${e.lastId}", "o|${e.id}")

    override fun enqueue(entry: OutboxEntry) = db.execute(
        "INSERT OR REPLACE INTO outbox (id, mailbox, op, created_ms, attempts, next_try_ms, failed_code, payload) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        entry.id, entry.mailbox, entry.op.wire, entry.createdMs, entry.attempts, entry.nextTryMs, entry.failedCode, payload(entry),
    )

    override fun outbox(): List<OutboxEntry> = db.query("SELECT * FROM outbox ORDER BY seq ASC") { r ->
        val id = r.string("id")
        val body = open(r.string("payload"), "o|$id")?.split("\n", limit = 2)
        val op = MailOp.of(r.string("op"))
        if (body == null || body.size < 2 || op == null) null
        else OutboxEntry(id, r.string("mailbox"), body[0], body[1], op, r.long("created_ms"), r.int("attempts"), r.long("next_try_ms"), r.stringOrNull("failed_code"))
    }.filterNotNull()

    override fun updateOutbox(entry: OutboxEntry) = db.execute(
        "UPDATE outbox SET attempts = ?, next_try_ms = ?, failed_code = ? WHERE id = ?", entry.attempts, entry.nextTryMs, entry.failedCode, entry.id,
    )

    override fun removeOutbox(id: String) = db.execute("DELETE FROM outbox WHERE id = ?", id)

    override fun snooze(s: DeviceSnooze) = db.execute("INSERT OR REPLACE INTO snooze (key, until_ms, payload) VALUES (?, ?, ?)", s.key, s.untilMs, seal("${s.mailbox}\n${s.cid}", "s|${s.key}"))

    override fun snoozes(): List<DeviceSnooze> = db.query("SELECT key, until_ms, payload FROM snooze ORDER BY until_ms ASC") { r ->
        open(r.string("payload"), "s|" + r.string("key"))?.split("\n", limit = 2)?.takeIf { it.size == 2 }?.let { DeviceSnooze(it[0], it[1], r.long("until_ms")) }
    }.filterNotNull()

    override fun unsnooze(mailbox: String, cid: String) = db.execute("DELETE FROM snooze WHERE key = ?", "$mailbox|$cid")

    override fun evict(size: CacheSize, nowMs: Long): Int {
        val rows = db.query("SELECT key, date_ms FROM conv") { it.string("key") to (it.longOrNull("date_ms") ?: 0L) }
        val gone = evictionVictims(rows, size, nowMs)
        if (gone.isEmpty()) return 0
        db.transaction { gone.forEach { db.execute("DELETE FROM conv WHERE key = ?", it); db.execute("DELETE FROM msg WHERE ckey = ?", it) } }
        return gone.size
    }

    override fun stats() = CacheStats(
        db.query("SELECT COUNT(*) AS n FROM conv") { it.int("n") }.firstOrNull() ?: 0,
        db.query("SELECT COUNT(*) AS n FROM msg") { it.int("n") }.firstOrNull() ?: 0,
    )

    override fun setting(key: String): String? = db.query("SELECT value FROM meta WHERE key = ?", listOf(key)) { it.stringOrNull("value") }.firstOrNull()

    override fun putSetting(key: String, value: String?) =
        if (value == null) db.execute("DELETE FROM meta WHERE key = ?", key) else db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", key, value)

    override fun clear() = db.transaction { for (t in listOf("conv", "msg", "outbox", "snooze", "meta")) db.execute("DELETE FROM $t") }

    fun close() = db.close()
}
