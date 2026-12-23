// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/**
 * A mail server in memory with INVENTED data (alice, bob, example.org: no real person, address or mail), for the demo, the screen tests
 * and the controller tests. It keeps the contract of the real one: newest first, a cursor per page, the same refusals when writes are off.
 * [offline] makes every call fail like a dead network; [failActionsWith] makes `actions` answer a given status-like refusal.
 */
class FakeMailBackend(private val nowMs: () -> Long = { 1_798_000_000_000L }, seed: Boolean = true) : MailBackend {
    class Conv(val chip: AccountChip, val cid: String, var messages: MutableList<ThreadMessage>, var starred: Boolean = false, var labels: MutableSet<String> = mutableSetOf(ConversationItem.INBOX), var category: String = "people")

    val mailboxList = mutableListOf(
        MailboxInfo("home", "Home", "alice@example.org", "gmail_api", "index", WriteInfo(available = true, enabled = true), writeEnabled = true),
        MailboxInfo("work", "Work", "alice@work.example.org", "imap", "index", WriteInfo(available = true, enabled = true), writeEnabled = true),
        MailboxInfo("old", "Old", "alice@old.example.org", "imap", "index", WriteInfo(available = true, enabled = false), writeEnabled = false),
    )
    val convs = mutableListOf<Conv>()
    var offline = false
    var failActionsWith: MailError? = null
    var version = 1L
    val actionLog = mutableListOf<Pair<String, List<OutOp>>>()
    val idempotencyKeys = mutableListOf<String>()
    var inboxCalls = 0

    init { if (seed) seedDemo() }

    private fun chip(id: String) = mailboxList.first { it.id == id }.let { AccountChip(it.id, it.label, it.address, it.provider) }

    /** Adds a conversation of [count] messages; [minutesAgo] is the age of the newest. */
    fun add(mailbox: String, cid: String, subject: String, from: MailAddress, minutesAgo: Int, body: String, unread: Boolean = true, count: Int = 1, category: String = "people", starred: Boolean = false, attachment: Boolean = false) {
        val msgs = (0 until count).map { i ->
            val age = minutesAgo + (count - 1 - i) * 90
            ThreadMessage(
                id = "$cid.m$i", threadId = cid, from = if (i % 2 == 0) from else MailAddress("Alice", "alice@example.org"), to = listOf("alice@example.org"),
                subject = if (i == 0) subject else "Re: $subject", snippet = body.take(80), date = MailDates.iso(nowMs() - age * 60_000L),
                flags = if (unread && i == count - 1) emptyList() else listOf("seen"), hasAtt = attachment && i == 0, containers = listOf(ConversationItem.INBOX),
                text = "$body\n\n(message ${i + 1} of $count)",
            )
        }
        convs += Conv(chip(mailbox), cid, msgs.toMutableList(), starred, category = category)
    }

    private fun seedDemo() {
        add("home", "c01", "Dinner on Friday?", MailAddress("Bob Rossi", "bob@example.org"), 12, "Hi Alice, are we still on for Friday at eight? I booked the small table.", count = 3)
        add("work", "c02", "Quarterly report draft", MailAddress("Carla Mendes", "carla@work.example.org"), 55, "Attached is the draft. Please send comments by Thursday.", attachment = true)
        add("home", "c03", "Your parcel is on its way", MailAddress("Shop", "orders@shop.example.org"), 130, "Parcel 4821 leaves the depot today.", category = "transactional")
        add("old", "c04", "Reunion photos", MailAddress("Dana Ito", "dana@example.org"), 300, "The photos from the weekend are in the shared album.", unread = false)
        add("work", "c05", "Standup moved to 10:30", MailAddress("Eli Novak", "eli@work.example.org"), 410, "Heads up: the standup moves to 10:30 from tomorrow.", count = 2)
        add("home", "c06", "Weekly digest", MailAddress("The Gazette", "news@gazette.example.org"), 700, "Ten stories you may have missed this week.", category = "newsletter", unread = false)
        add("home", "c07", "Birthday plans", MailAddress("Bob Rossi", "bob@example.org"), 1500, "Shall we surprise Dana on Saturday?", starred = true, unread = false)
        add("work", "c08", "Invoice 2026-114", MailAddress("Accounts", "accounts@vendor.example.org"), 2900, "Invoice 2026-114 is attached. Payment is due in 30 days.", category = "transactional", attachment = true)
        for (i in 9..30) add(listOf("home", "work", "old")[i % 3], "c" + i.toString().padStart(2, '0'), "Note number $i", MailAddress("Bob Rossi", "bob@example.org"), 3000 + i * 400, "A short invented note, number $i.", unread = i % 4 == 0)
    }

    private fun check() { if (offline) throw MailError(MailErrorKind.NETWORK, "network") }
    private fun ms(c: Conv) = c.messages.maxOf { MailDates.epochMs(it.date) ?: 0L }
    private fun item(c: Conv): ConversationItem {
        val last = c.messages.last()
        return ConversationItem(
            cid = c.cid, mailbox = c.chip, subject = c.messages.first().subject, snippet = last.snippet, from = last.from, lastId = last.id, threadId = c.cid,
            participants = c.messages.map { it.from.display }.distinct().take(3), date = last.date, firstDate = c.messages.first().date, count = c.messages.size,
            unread = c.messages.count { !it.seen }, starred = c.starred, hasAtt = c.messages.any { it.hasAtt }, labels = c.labels.sorted(), category = c.category,
            needsReply = c.category == "people" && last.from.addr != "alice@example.org",
        )
    }

    override suspend fun mailboxes(): List<MailboxInfo> { check(); return mailboxList.toList() }

    override suspend fun inbox(filter: InboxFilter, cursor: String?, limit: Int): InboxPage {
        check(); inboxCalls++
        val all = convs.filter { ConversationItem.INBOX in it.labels }
            .filter { filter.accounts.isEmpty() || it.chip.id in filter.accounts }
            .map(::item)
            .filter { !filter.unreadOnly || it.isUnread }.filter { !filter.starredOnly || it.starred }
            .sortedByDescending { MailDates.epochMs(it.date) }
        val from = cursor?.removePrefix("p")?.toIntOrNull() ?: 0
        val page = all.drop(from).take(limit)
        return InboxPage(page, if (from + limit < all.size) "p${from + limit}" else null, mailboxList.map { AccountState(it.id, it.label, it.address, it.provider) })
    }

    override suspend fun search(q: String, accounts: List<String>, cursor: String?, limit: Int): SearchPage {
        check()
        val words = q.lowercase().split(' ').filter { it.isNotBlank() && !it.contains(':') }
        val hits = convs.filter { accounts.isEmpty() || it.chip.id in accounts }
            .filter { c -> words.all { w -> (c.messages.joinToString(" ") { it.subject + " " + it.text + " " + it.from.display }).lowercase().contains(w) } }
            .map(::item).sortedByDescending { MailDates.epochMs(it.date) }
        val from = cursor?.removePrefix("p")?.toIntOrNull() ?: 0
        return SearchPage(hits.drop(from).take(limit), if (from + limit < hits.size) "p${from + limit}" else null, "text")
    }

    override suspend fun conversation(mailbox: String, cid: String): Conversation {
        check()
        val c = convs.firstOrNull { it.chip.id == mailbox && it.cid == cid } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.not_found")
        return Conversation(cid, c.chip, c.messages.map { it.copy(text = null) })
    }

    override suspend fun message(mailbox: String, id: String): ThreadMessage {
        check()
        return convs.filter { it.chip.id == mailbox }.flatMap { it.messages }.firstOrNull { it.id == id } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.not_found")
    }

    override suspend fun changes(mailbox: String, cursor: Long): ChangesAnswer { check(); return ChangesAnswer(version, version != cursor, cursor > version) }

    override suspend fun actions(mailbox: String, ops: List<OutOp>, idempotencyKey: String): ActionsResult {
        check()
        failActionsWith?.let { throw it }
        val info = mailboxList.firstOrNull { it.id == mailbox } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.mailbox")
        if (!info.canWrite) throw MailError(MailErrorKind.REFUSED, if (!info.write.available) "mail.write_disabled" else "mail.write_off")
        if (ops.size > 20 || ops.sumOf { it.ids.size } > 200) throw MailError(MailErrorKind.REFUSED, "mail.too_many")
        actionLog += mailbox to ops; idempotencyKeys += idempotencyKey
        val applied = mutableListOf<String>(); val failed = mutableListOf<FailedId>()
        for (o in ops) for (id in o.ids) {
            val c = convs.firstOrNull { it.chip.id == mailbox && it.messages.any { m -> m.id == id } }
            if (c == null) { failed += FailedId(id, "mail.not_found"); continue }
            when (o.op) {
                MailOp.ARCHIVE -> c.labels.remove(ConversationItem.INBOX)
                MailOp.UNARCHIVE -> c.labels.add(ConversationItem.INBOX)
                MailOp.STAR -> c.starred = true
                MailOp.UNSTAR -> c.starred = false
                MailOp.READ -> c.messages.indices.forEach { i -> c.messages[i].let { m -> if (m.id == id) c.messages[i] = m.copy(flags = (m.flags + "seen").distinct()) } }
                MailOp.UNREAD -> c.messages.indices.forEach { i -> c.messages[i].let { m -> if (m.id == id) c.messages[i] = m.copy(flags = m.flags - "seen") } }
            }
            applied += id
        }
        version++
        return ActionsResult("undo-$version", applied.distinct(), failed)
    }
}
