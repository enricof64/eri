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
        MailboxInfo("home", "Home", "alice@example.org", "gmail_api", "index", WriteInfo(available = true, enabled = true), writeEnabled = true, send = SendInfo(available = true, enabled = true, signature = "Alice")),
        MailboxInfo("work", "Work", "alice@work.example.org", "imap", "index", WriteInfo(available = true, enabled = true), writeEnabled = true, send = SendInfo(available = true, enabled = true, signature = "")),
        MailboxInfo("old", "Old", "alice@old.example.org", "imap", "index", WriteInfo(available = true, enabled = false), writeEnabled = false),
        MailboxInfo("nova", "Nova (assistant)", "nova@example.org", "imap", "index", ownerKind = "agent"),
    )
    /** What a folder list looks like: ids as the server gives them, a sub-folder named with a slash. */
    val folderList = listOf(
        FolderInfo("INBOX", "Inbox", "inbox"), FolderInfo("Drafts", "Drafts", "drafts"), FolderInfo("Sent", "Sent", "sent"), FolderInfo("Archive", "Archive", "archive"),
        FolderInfo("Trash", "Trash", "trash"), FolderInfo("Spam", "Spam", "spam"), FolderInfo("Projects", "Projects"), FolderInfo("Projects/2026", "Projects/2026"),
    )
    /** The person's own labels (Gmail-like): none by default, so a test or the demo adds them. */
    val labelList = mutableListOf<FolderInfo>()
    val savedList = mutableListOf<SavedSearch>()
    val templateList = mutableListOf<MailTemplate>()
    val labelCalls = mutableListOf<Triple<String, List<String>, Pair<String, Boolean>>>()
    var featureFlags = MailFeatures(contacts = true, signals = true, unsubscribe = true, invites = true, inviteAnswers = true, assistDraft = true)
    val contactBook = listOf(ContactSuggestion("Bob Rossi", listOf("bob@example.org")), ContactSuggestion("Carla Mendes", listOf("carla@work.example.org")), ContactSuggestion("Dana Ito", listOf("dana@example.org")))
    var assistResponder: (AssistRequest) -> AssistResult = { r -> AssistResult("[${r.mode.wire}/${r.tone?.wire ?: "-"}] ${r.instruction}".trim(), if (r.mode == AssistMode.REPLY || r.mode == AssistMode.REPLY_ALL) null else null, "en") }
    var assistError: MailError? = null
    val assistCalls = mutableListOf<AssistRequest>()
    /** A card as the server holds it, with the headers a reply must carry. */
    class Card(val nonce: String, var view: CardView, val inReplyTo: String, val references: String, val original: List<AttachmentInfo> = emptyList())
    /** What the fake server accepted as uploads, by card (name to bytes), and what it refuses (a name containing `virus` is stopped by its file check). */
    val uploads = mutableMapOf<String, MutableList<Pair<String, ByteArray>>>()
    var attachLimits = CardLimits()
    val cards = mutableMapOf<String, Card>()
    /** Messages that left (the undo window of each is over unless it was undone). */
    val sent = mutableListOf<CardView>()
    val drafts = mutableListOf<CardView>()
    var cardSeq = 0
    var failSendWith: MailError? = null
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
                text = "$body\n\n(message ${i + 1} of $count)", unsubscribe = category == "newsletter",
            )
        }
        convs += Conv(chip(mailbox), cid, msgs.toMutableList(), starred, category = category)
    }

    /** A message in a folder other than the Inbox (Sent, Trash, ...), read only demo data. */
    fun addIn(mailbox: String, folder: String, cid: String, subject: String, from: MailAddress, minutesAgo: Int, body: String) {
        add(mailbox, cid, subject, from, minutesAgo, body, unread = false)
        convs.last().labels.apply { clear(); add(folder) }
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
        addIn("home", "Sent", "s01", "Evening plans", MailAddress("Alice", "alice@example.org"), 20, "Yes, eight works for me.")
        addIn("home", "Trash", "t01", "Old offer", MailAddress("Shop", "orders@shop.example.org"), 5000, "An offer you did not need.")
        addIn("nova", "INBOX", "n01", "Weekly summary", MailAddress("Nova", "nova@example.org"), 90, "Nova filed 4 receipts and archived 12 newsletters this week.")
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

    var mailboxCalls = 0
    /** Tests: what the server's event stream says. */
    val serverEvents = kotlinx.coroutines.flow.MutableSharedFlow<Unit>(extraBufferCapacity = 8)
    override fun mailboxEvents(): kotlinx.coroutines.flow.Flow<Unit> = serverEvents
    override suspend fun mailboxes(): List<MailboxInfo> { check(); mailboxCalls++; return mailboxList.toList() }

    override suspend fun inbox(filter: InboxFilter, cursor: String?, limit: Int): InboxPage {
        check(); inboxCalls++
        val folder = filter.container ?: ConversationItem.INBOX
        val persons = mailboxList.filter { !it.isAgent }.map { it.id }
        val all = convs.filter { folder in it.labels }
            .filter { if (filter.accounts.isEmpty()) it.chip.id in persons else it.chip.id in filter.accounts }
            .map(::item)
            .filter { !filter.unreadOnly || it.isUnread }.filter { !filter.starredOnly || it.starred }
            .sortedByDescending { MailDates.epochMs(it.date) }
        val from = cursor?.removePrefix("p")?.toIntOrNull() ?: 0
        val page = all.drop(from).take(limit)
        return InboxPage(page, if (from + limit < all.size) "p${from + limit}" else null, mailboxList.filter { !it.isAgent }.map { AccountState(it.id, it.label, it.address, it.provider) })
    }

    override suspend fun search(q: String, accounts: List<String>, cursor: String?, limit: Int, container: String?): SearchPage {
        check()
        val words = q.lowercase().split(' ').filter { it.isNotBlank() && !it.contains(':') }
        val persons = mailboxList.filter { !it.isAgent }.map { it.id }
        val hits = convs.filter { if (accounts.isEmpty()) it.chip.id in persons else it.chip.id in accounts }.filter { container == null || container in it.labels }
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
                MailOp.ARCHIVE -> { c.labels.remove(ConversationItem.INBOX); c.labels.add("Archive") }
                MailOp.UNARCHIVE -> { c.labels.remove("Archive"); c.labels.add(ConversationItem.INBOX) }
                MailOp.TRASH -> { c.labels.clear(); c.labels.add("Trash") }
                MailOp.SPAM -> { c.labels.clear(); c.labels.add("Spam") }
                MailOp.RESTORE, MailOp.NOT_SPAM -> { c.labels.clear(); c.labels.add(ConversationItem.INBOX) }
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

    // ── folders, agents, features ───────────────────────────────────────────────

    override suspend fun folders(mailbox: String): List<FolderInfo> {
        check()
        if (mailboxList.none { it.id == mailbox }) throw MailError(MailErrorKind.NOT_FOUND, "mail.mailbox")
        return (folderList + labelList).map { f ->
            val mine = convs.filter { it.chip.id == mailbox && f.id in it.labels }
            f.copy(unread = mine.count { c -> c.messages.any { !it.seen } }, total = mine.size)
        }
    }

    override suspend fun boxMessages(mailbox: String, container: String?, cursor: String?, limit: Int): InboxPage {
        check()
        val folder = container ?: ConversationItem.INBOX
        val all = convs.filter { it.chip.id == mailbox && folder in it.labels }.map(::item).sortedByDescending { MailDates.epochMs(it.date) }
        val from = cursor?.removePrefix("p")?.toIntOrNull() ?: 0
        return InboxPage(all.drop(from).take(limit), if (from + limit < all.size) "p${from + limit}" else null)
    }

    override suspend fun boxThread(mailbox: String, threadId: String): Conversation = message(mailbox, "$threadId.m0").let { conversation(mailbox, threadId) }

    override suspend fun features(): MailFeatures { check(); return featureFlags }

    override suspend fun contacts(q: String): List<ContactSuggestion> {
        check()
        if (!featureFlags.contacts || q.trim().length < 2) return emptyList()
        return contactBook.filter { c -> c.display.contains(q.trim(), true) || c.addresses.any { it.contains(q.trim(), true) } }
    }

    /** What a message's headers offer; a newsletter of the demo offers both ways. */
    val unsubOffers = mutableMapOf<String, UnsubOffer>()
    var oneClickStatus = "done"
    val unsubCalls = mutableListOf<Pair<String, String>>()

    override suspend fun unsubscribeOffer(mailbox: String, messageId: String): UnsubOffer? {
        check()
        if (!featureFlags.unsubscribe) throw MailError(MailErrorKind.NOT_FOUND, "mail.unsubscribe_disabled")
        return unsubOffers[messageId] ?: UnsubOffer(listOf(UnsubMethod("one_click", host = "lists.example.net"), UnsubMethod("mailto", to = "leave@lists.example.net")), host = "lists.example.net")
    }

    override suspend fun unsubscribe(mailbox: String, messageId: String, method: String): UnsubReply? {
        check(); unsubCalls += mailbox to method
        if (!featureFlags.unsubscribe) throw MailError(MailErrorKind.NOT_FOUND, "mail.unsubscribe_disabled")
        if (method == "one_click") return UnsubReply("one_click", oneClickStatus, "lists.example.net")
        val id = "mc_" + (++cardSeq).toString(16).padStart(32, '0')
        val view = CardView(id, "draft", mailbox, listOf("leave@lists.example.net"), emptyList(), "unsubscribe", "Please unsubscribe this address from your mailing list.\n", windowS = 10.0)
        cards[id] = Card("nonce-$id", view, "", "")
        return UnsubReply("mailto", cardId = id, nonce = "nonce-$id", card = view)
    }

    /** The addresses the address book was asked about (the sender card tests count them). */
    val senderCardCalls = mutableListOf<String>()

    override suspend fun senderCard(address: String): SenderCard? {
        check(); senderCardCalls += address
        if (!featureFlags.contacts) throw MailError(MailErrorKind.NOT_FOUND, "mail.contacts_disabled")
        val c = contactBook.firstOrNull { b -> b.addresses.any { it.equals(address, true) } } ?: return SenderCard(address, known = false)
        return SenderCard(address, known = true, contact = SenderContact(c.name, company = "Example Org", job = "Engineer", lastInteraction = "2026-11-02", notes = 2))
    }

    /** The invitation each message carries (tests put them here); [organizerDiffers] makes the answer ask the person to confirm first. */
    val invites = mutableMapOf<String, InviteInfo>()
    val organizerDiffers = mutableSetOf<String>()
    val inviteAnswerCalls = mutableListOf<Triple<String, InviteResponse, Boolean>>()

    override suspend fun invite(mailbox: String, messageId: String): InviteInfo? {
        check()
        if (!featureFlags.invites) throw MailError(MailErrorKind.NOT_FOUND, "mail.invites_disabled")
        return invites[messageId]
    }

    override suspend fun inviteAnswer(mailbox: String, messageId: String, response: InviteResponse, organizerConfirmed: Boolean): ComposeAnswer {
        check(); inviteAnswerCalls += Triple(messageId, response, organizerConfirmed)
        if (!featureFlags.inviteAnswers) throw MailError(MailErrorKind.NOT_FOUND, "mail.invites_disabled")
        val inv = invites[messageId] ?: throw MailError(MailErrorKind.REFUSED, "mail.invite_none")
        if (inv.cancelled) throw MailError(MailErrorKind.REFUSED, "mail.invite_cancelled")
        if (messageId in organizerDiffers && !organizerConfirmed) throw MailError(MailErrorKind.REFUSED, "mail.invite_organizer_differs")
        val id = "mc_" + (++cardSeq).toString(16).padStart(32, '0')
        val word = when (response) { InviteResponse.ACCEPT -> "Accepted"; InviteResponse.DECLINE -> "Declined"; InviteResponse.TENTATIVE -> "Tentative" }
        val view = CardView(id, "draft", mailbox, listOfNotNull(inv.organizer?.addr), emptyList(), "$word: ${inv.title}", "${word.lowercase()}: ${inv.title}\n", windowS = 10.0)
        cards[id] = Card("nonce-$id", view, "", "")
        return ComposeAnswer(id, "nonce-$id", view)
    }

    /** Thread AI: tests set what the server answers; [summaryCalls] / [replyCalls] count the questions that reached it. */
    var aiFeaturesAnswer = AiFeatures(replies = true, extract = true, translate = true)
    var summaryAnswer: (Boolean) -> SummaryAnswer = { SummaryAnswer("ready", summary = ThreadSummary(listOf("Bob asks to move the meeting."), listOf("Which day suits you?"), listOf(SummaryAction("Reply to Bob", "me", "2026-12-30"))), lang = "en") }
    var storedSummary: SummaryAnswer = SummaryAnswer("none")
    var smartAnswer = SmartRepliesAnswer("ready", replies = listOf("Yes, that works for me.", "Can we do Friday instead?"))
    var aiError: MailError? = null
    val summaryCalls = mutableListOf<Boolean>()
    var replyCalls = 0

    override suspend fun aiFeatures(): AiFeatures { check(); return aiFeaturesAnswer }

    override suspend fun threadSummary(mailbox: String, threadId: String, run: Boolean, force: Boolean): SummaryAnswer {
        check(); aiError?.let { throw it }
        if (!run) return storedSummary
        summaryCalls += force
        return summaryAnswer(force)
    }

    override suspend fun smartReplies(mailbox: String, threadId: String): SmartRepliesAnswer {
        check(); replyCalls++; aiError?.let { throw it }
        return smartAnswer
    }

    var replyAnswer = ThreadReplyAnswer("ready", variants = listOf(ReplyVariant("Short yes", "", "Yes, that works for me."), ReplyVariant("Ask first", "", "Could you send the details first?")))
    val threadReplyCalls = mutableListOf<List<String>>()
    override suspend fun threadReply(mailbox: String, threadId: String, instruction: String, tone: String, length: String): ThreadReplyAnswer {
        check(); threadReplyCalls += listOf(threadId, instruction, tone, length); aiError?.let { throw it }
        return replyAnswer
    }

    var askAnswer = AskAnswer("ready", answer = "Bob proposes Friday.", cites = listOf(AskCitation("m1", "Bob", "2026-12-01T09:00:00", "1")))
    val askCalls = mutableListOf<List<String?>>()

    override suspend fun askThread(mailbox: String, threadId: String, question: String, history: List<AskTurn>, messageId: String?): AskAnswer {
        check(); aiError?.let { throw it }
        askCalls += listOf(threadId, question, history.size.toString(), messageId)
        return askAnswer
    }

    /** What «Send to the Finance agent» answers; [financeOrderCalls] holds `send:<id>` or `read:<id>`. */
    var financeOrderAnswer = FinanceOrderAnswer("pending", summary = "BUY 25 Atlas World ETF", approvalId = "ap-1")
    val financeOrderCalls = mutableListOf<String>()

    override suspend fun financeOrder(mailbox: String, messageId: String, send: Boolean): FinanceOrderAnswer {
        check(); aiError?.let { throw it }
        financeOrderCalls += (if (send) "send:" else "read:") + messageId
        return if (send || financeOrderSent) { financeOrderSent = true; financeOrderAnswer } else FinanceOrderAnswer("none")
    }
    var financeOrderSent = false

    var translateAnswer = TranslateAnswer("ready", translation = "Hello, can we meet on Friday?", sourceLang = "it", lang = "en")
    val translateCalls = mutableListOf<List<String>>()

    override suspend fun translateMessage(mailbox: String, messageId: String, lang: String): TranslateAnswer {
        check(); aiError?.let { throw it }
        translateCalls += listOf(mailbox, messageId, lang)
        return translateAnswer
    }

    /** Proposals the server "finds" (tests put them here); [extractCalls] holds `run` for each ask and `accept:<id>` / `dismiss:<id>` for each decision. */
    var extractAnswer = ExtractAnswer("ready", proposals = listOf(
        ExtractProposal("d1", "date", title = "Dinner with Nova", start = "2026-12-31T20:00", quote = "Friday at eight"),
        ExtractProposal("t1", "task", title = "Book the table", due = "2026-12-30", quote = "please book the table"),
    ))
    var storedExtract = ExtractAnswer("none")
    var decisionError: MailError? = null
    val extractCalls = mutableListOf<String>()

    override suspend fun extractProposals(mailbox: String, threadId: String, run: Boolean): ExtractAnswer {
        check(); aiError?.let { throw it }
        if (!run) return storedExtract
        extractCalls += "run"
        return extractAnswer
    }

    override suspend fun extractDecide(mailbox: String, threadId: String, proposalId: String, accept: Boolean, target: String): ExtractDecision {
        check(); decisionError?.let { throw it }
        extractCalls += (if (accept) "accept:" else "dismiss:") + proposalId + (if (target.isNotBlank()) "@$target" else "")
        return ExtractDecision(proposalId, if (accept) "accepted" else "dismissed", if (accept) "calendar:x" else "")
    }

    var sourceAnswer = MessageSource(listOf("from" to "Bob <bob@example.org>", "subject" to "Dinner on Friday?"), "Hi, are we still on for Friday at eight?")
    val sourceCalls = mutableListOf<String>()
    override suspend fun messageSource(mailbox: String, messageId: String): MessageSource { check(); sourceCalls += messageId; return sourceAnswer }

    /** Bytes a preview returns per attachment id; null = no preview. */
    val previews = mutableMapOf<String, ByteArray>()
    val previewCalls = mutableListOf<String>()
    override suspend fun attachmentPreview(mailbox: String, messageId: String, attachmentId: String): ByteArray? { check(); previewCalls += attachmentId; return previews[attachmentId] }

    /** The signals each message has (tests put them here); [signalCalls] counts the questions. */
    val signalList = mutableMapOf<String, List<MessageSignal>>()
    val signalCalls = mutableListOf<String>()

    override suspend fun signals(mailbox: String, messageId: String): List<MessageSignal> {
        check(); signalCalls += messageId
        if (!featureFlags.signals) throw MailError(MailErrorKind.NOT_FOUND, "mail.signals_disabled")
        return signalList[messageId].orEmpty()
    }

    override suspend fun html(mailbox: String, id: String): String? {
        check()
        val m = message(mailbox, id)
        return if (m.hasHtml) "<html><body><p>${m.text.orEmpty()}</p></body></html>" else null
    }

    override suspend fun attachment(mailbox: String, messageId: String, attachmentId: String): ByteArray {
        check(); message(mailbox, messageId)
        return "invented attachment $attachmentId".encodeToByteArray()
    }

    // ── the composer card, with the rules of the server's compose.py ─────────────

    private fun prefix(subject: String, tag: String): String {
        val s = subject.trim().replace(Regex("\\s+"), " ")
        return if (Regex("^$tag\\s*:", RegexOption.IGNORE_CASE).containsMatchIn(s)) s else (if (tag == "re") "Re: " else "Fwd: ") + s
    }

    override suspend fun compose(mailbox: String, mode: ComposeMode, messageId: String?, body: String, subject: String): ComposeAnswer {
        check()
        val info = mailboxList.firstOrNull { it.id == mailbox } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.mailbox")
        if (info.isAgent) throw MailError(MailErrorKind.REFUSED, "mail.unsupported")
        if (!info.canSend) throw MailError(MailErrorKind.REFUSED, "mail.reply_not_enabled")
        var to = emptyList<String>(); var cc = emptyList<String>(); var subj = subject; var quote = ""; var irt = ""; var refs = ""
        var original = emptyList<AttachmentInfo>()
        if (mode != ComposeMode.NEW) {
            val m = convs.filter { it.chip.id == mailbox }.flatMap { it.messages }.firstOrNull { it.id == messageId } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.not_found")
            val own = setOf(info.address.lowercase())
            irt = "<${m.id}@example.org>"; refs = irt
            val lines = m.text.orEmpty().lines()
            if (mode == ComposeMode.FORWARD) {
                subj = prefix(m.subject, "fwd"); original = m.attachments
                quote = "\n\n---------- Forwarded message ----------\nFrom: ${m.from.addr}\nDate: ${m.date}\n" + lines.joinToString("\n")
            } else {
                to = listOf(m.from.addr.lowercase())
                if (mode == ComposeMode.REPLY_ALL) cc = (m.to + m.cc).map { it.lowercase() }.distinct().filter { it !in own && it !in to }
                subj = prefix(m.subject, "re")
                quote = "\n\nOn ${m.date.take(10)}, ${m.from.display} wrote:\n" + lines.joinToString("\n") { "> $it" }
            }
        }
        // the signature is part of the text, above the quote (compose.py): the app never adds it again
        val sig = info.send.signature
        val text = (if (body.isNotBlank() || sig.isNotBlank()) body + (if (sig.isNotBlank()) "\n\n-- \n$sig" else "") else "") + quote
        val id = "mc_" + (++cardSeq).toString(16).padStart(32, '0')
        val view = CardView(id, "draft", mailbox, to, cc, subj, text, info.address,
            mailboxList.filter { it.canSend }.map { FromOption(it.label, it.address, it.id == mailbox) }, info.send.aliases, windowS = info.send.undoS.toDouble())
        cards[id] = Card("nonce-$id", view, irt, refs, original)
        return ComposeAnswer(id, "nonce-$id", view, original.map { OriginalFile(it.name, it.size) })
    }

    private fun withFiles(c: Card): CardView {
        val files = uploads[c.view.id].orEmpty().mapIndexed { i, (n, b) -> CardFile(i, n, b.size.toLong(), "upload", include = true) }
        c.view = c.view.copy(attachments = if (files.isEmpty()) null else CardAttachments(files, files.size, files.sumOf { it.size }, attachLimits))
        return c.view
    }

    override suspend fun cardAttach(cardId: String, name: String, bytes: ByteArray): CardView {
        check(); val c = cards[cardId] ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.card_missing")
        if (bytes.isEmpty()) throw MailError(MailErrorKind.REFUSED, "mail.attach_empty")
        if ("virus" in name) throw MailError(MailErrorKind.REFUSED, "mail.attach_blocked")
        val list = uploads.getOrPut(cardId) { mutableListOf() }
        if (list.size >= attachLimits.files) throw MailError(MailErrorKind.REFUSED, "mail.attach_count")
        if (list.sumOf { it.second.size } + bytes.size > attachLimits.totalBytes) throw MailError(MailErrorKind.REFUSED, "mail.attach_size")
        list += name to bytes
        return withFiles(c)
    }

    override suspend fun cardDetach(cardId: String, index: Int): CardView {
        check(); val c = cards[cardId] ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.card_missing")
        val list = uploads[cardId] ?: mutableListOf()
        if (index !in list.indices) throw MailError(MailErrorKind.NOT_FOUND, "mail.attach_missing")
        list.removeAt(index)
        return withFiles(c)
    }

    override suspend fun cardCarryAttachments(mailbox: String, cardId: String, messageId: String): CarryAnswer {
        check(); val c = cards[cardId] ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.card_missing")
        val skipped = mutableListOf<SkippedFile>()
        for (a in c.original) {
            if (a.size > attachLimits.totalBytes) { skipped += SkippedFile(a.name, "limit"); continue }
            uploads.getOrPut(cardId) { mutableListOf() } += a.name to "invented attachment ${a.id}".encodeToByteArray()
        }
        return CarryAnswer(withFiles(c), skipped)
    }

    private fun card(id: String, nonce: String): Card = cards[id]?.takeIf { it.nonce == nonce } ?: throw MailError(MailErrorKind.REFUSED, "mail.nonce")

    override suspend fun cardSend(cardId: String, nonce: String, mode: SendMode, account: String, fields: CardFields): CardView {
        check(); failSendWith?.let { throw it }
        val c = card(cardId, nonce)
        val v = c.view.copy(to = fields.to, cc = fields.cc, bcc = fields.bcc, subject = fields.subject, body = fields.body, from = fields.from.ifBlank { c.view.from }, account = account.ifBlank { c.view.account })
        if (mode == SendMode.DRAFT) {
            c.view = v.copy(state = "draft", draftRev = v.draftRev + 1, result = "saved to Drafts"); drafts += c.view; return c.view
        }
        if (v.to.isEmpty()) throw MailError(MailErrorKind.REFUSED, "mail.no_recipient")
        c.view = v.copy(state = "sending", undoLeftS = v.windowS); sent += c.view
        return c.view
    }

    override suspend fun cardUndo(cardId: String, nonce: String): CardView {
        check(); val c = card(cardId, nonce)
        c.view = c.view.copy(state = "undone", undoLeftS = null); sent.removeAll { it.id == cardId }
        return c.view
    }

    override suspend fun cardGet(cardId: String): CardView { check(); return cards[cardId]?.view ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.not_found") }

    override suspend fun cardDiscard(cardId: String, nonce: String) { check(); card(cardId, nonce); cards.remove(cardId) }

    override suspend fun setSignature(mailbox: String, signature: String) {
        check()
        val i = mailboxList.indexOfFirst { it.id == mailbox }.takeIf { it >= 0 } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.mailbox")
        mailboxList[i] = mailboxList[i].copy(send = mailboxList[i].send.copy(signature = signature))
    }

    val flagCalls = mutableListOf<Triple<String, MailboxFlag, Boolean>>()
    override suspend fun setMailboxFlag(mailbox: String, flag: MailboxFlag, on: Boolean) {
        check(); flagCalls += Triple(mailbox, flag, on)
        val i = mailboxList.indexOfFirst { it.id == mailbox }.takeIf { it >= 0 } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.mailbox")
        val b = mailboxList[i]
        mailboxList[i] = when (flag) {
            MailboxFlag.WRITE -> b.copy(writeEnabled = on, write = b.write.copy(enabled = on))
            MailboxFlag.SEND -> b.copy(send = b.send.copy(enabled = on, available = on))
        }
    }

    val feedback = mutableListOf<Triple<String, String, FilterAction>>()
    val policies = mutableMapOf<String, FilterPolicy>()

    override suspend fun filterFeedback(accountId: String, messageId: String, action: FilterAction) {
        check(); if (!featureFlags.mailFilter) throw MailError(MailErrorKind.NOT_FOUND, "http_404")
        feedback += Triple(accountId, messageId, action)
    }
    override suspend fun filterPolicy(accountId: String): FilterPolicy { check(); return policies[accountId] ?: FilterPolicy(accountId) }
    override suspend fun setFilterPolicy(policy: FilterPolicy): FilterPolicy { check(); policies[policy.accountId] = policy; return policy }

    override suspend fun assistDraft(req: AssistRequest): AssistResult {
        check(); assistCalls += req
        if (!featureFlags.assistDraft) throw MailError(MailErrorKind.NOT_FOUND, "http_404")
        assistError?.let { throw it }
        return assistResponder(req)
    }

    private var nextId = 1
    override suspend fun savedSearches(): List<SavedSearch> { check(); return savedList.toList() }
    override suspend fun saveSearch(name: String, text: String): SavedSearch {
        check()
        if (savedList.size >= 30) throw MailError(MailErrorKind.REFUSED, "mail.saved_search_limit")
        return SavedSearch("ss_${nextId++}", name.ifBlank { text.take(40) }, text).also { savedList += it }
    }
    override suspend fun renameSavedSearch(id: String, name: String, text: String): SavedSearch {
        check()
        val i = savedList.indexOfFirst { it.id == id }.takeIf { it >= 0 } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.saved_search_not_found")
        return savedList[i].copy(name = name, text = text).also { savedList[i] = it }
    }
    override suspend fun deleteSavedSearch(id: String) { check(); if (!savedList.removeAll { it.id == id }) throw MailError(MailErrorKind.NOT_FOUND, "mail.saved_search_not_found") }

    override suspend fun templates(): List<MailTemplate> { check(); return templateList.toList() }
    override suspend fun saveTemplate(id: String?, name: String, subject: String, body: String): MailTemplate {
        check()
        if (id == null) return MailTemplate("tp_${nextId++}", name, subject, body).also { templateList += it }
        val i = templateList.indexOfFirst { it.id == id }.takeIf { it >= 0 } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.template_not_found")
        return templateList[i].copy(name = name, subject = subject, body = body).also { templateList[i] = it }
    }
    override suspend fun deleteTemplate(id: String) { check(); if (!templateList.removeAll { it.id == id }) throw MailError(MailErrorKind.NOT_FOUND, "mail.template_not_found") }
    override suspend fun fillTemplate(id: String, recipientName: String, myName: String): FilledTemplate {
        check()
        val t = templateList.firstOrNull { it.id == id } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.template_not_found")
        fun f(x: String) = x.replace("{{name}}", recipientName.ifBlank { "there" }).replace("{{me}}", myName)
        return FilledTemplate(t.id, f(t.subject), f(t.body))
    }

    override suspend fun labelAction(mailbox: String, ids: List<String>, label: String, add: Boolean, idempotencyKey: String): ActionsResult {
        check()
        failActionsWith?.let { throw it }
        val info = mailboxList.firstOrNull { it.id == mailbox } ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.mailbox")
        if (!info.canWrite) throw MailError(MailErrorKind.REFUSED, if (!info.write.available) "mail.write_disabled" else "mail.write_off")
        labelCalls += Triple(mailbox, ids, label to add)
        val applied = mutableListOf<String>(); val failed = mutableListOf<FailedId>()
        for (id in ids) {
            val c = convs.firstOrNull { it.chip.id == mailbox && it.messages.any { m -> m.id == id } }
            if (c == null) { failed += FailedId(id, "mail.not_found"); continue }
            if (add) c.labels.add(label) else c.labels.remove(label)
            applied += id
        }
        version++
        return ActionsResult("undo-$version", applied, failed)
    }

    override suspend fun undoActions(mailbox: String, undoId: String) { check() }

    // ── attachments into ERI Files ──
    var filingOn = true
    var filingFail: MailError? = null
    var filingSuggestions: List<FilingSuggestion> = listOf(FilingSuggestion("f-ins", "erin-docs", listOf("Housing", "Home insurance"), "erin-docs / Housing / Home insurance", 0.9, "insurance policy"))
    var filingAttachments: List<FilingAttachment> = listOf(FilingAttachment("a1", "policy.pdf", 52_000, "application/pdf"), FilingAttachment("a2", "receipt.pdf", 8_000, "application/pdf"))
    val filingApprovals = mutableListOf<Triple<String, String?, Boolean>>()
    val filingUndos = mutableListOf<String>()

    override suspend fun filingAvailable(): Boolean { check(); return filingOn }

    override suspend fun filingPropose(mailbox: String, messageId: String): FilingProposals {
        check(); filingFail?.let { throw it }
        return FilingProposals(filingAttachments.map { a -> FilingItem("p-${a.id}", "proposed", "nonce-${a.id}", FilingAttachment(a.id, a.name, a.size, a.mime), filingSuggestions) })
    }

    override suspend fun filingTree(): FilingTree { check(); return FilingTree(listOf(FilingFolder("f-ins", "erin-docs", listOf("Housing", "Home insurance"), true), FilingFolder("d-health", "erin-docs", listOf("Health"), true))) }

    override suspend fun filingApprove(mailbox: String, proposalId: String, nonce: String, folder: String?, toSort: Boolean): FilingItem {
        check(); filingFail?.let { throw it }
        filingApprovals += Triple(proposalId, folder, toSort)
        val aid = proposalId.removePrefix("p-")
        return FilingItem(proposalId, "saved", nonce, FilingAttachment(aid), emptyList(), saved = FilingSaved("file-$aid", "saved-$aid", "erin-docs", folder ?: "inbox", toSort = toSort))
    }

    override suspend fun filingUndo(mailbox: String, proposalId: String, nonce: String): FilingItem {
        check(); filingUndos += proposalId
        val aid = proposalId.removePrefix("p-")
        return FilingItem(proposalId, "undone", nonce, FilingAttachment(aid), filingSuggestions)
    }
}
