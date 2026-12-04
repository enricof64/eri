// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.mail.MailCardApi
import io.github.enricof64.eri.shared.mail.MailCardRef
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow

/**
 * A scripted backend for development and tests: three chats, a long Markdown answer streamed in small pieces.
 * No network, no server: the iOS app runs on it with the debug launch argument `-eriDevFixture` (see :app-ios-chat),
 * and the controller tests drive it directly. Everything here is invented sample text.
 */
class FixtureChatBackend(
    /** Pause between streamed pieces; 0 in tests. */
    private val pieceDelayMs: Long = 45,
    private val answer: String = FIXTURE_ANSWER,
    /** The state the fixture's email card starts in: `draft`, `sending` (a window that does not end) or `sent`. */
    mailState: String = "draft",
    /** The All / Chat / Voice / Code filter row, with a voice chat and a Code session added to the sample chats (ERI Chat on iOS). */
    private val filters: Boolean = false,
    /** Whether the fixture's work-space server answers (the airplane switch of `-eriDevAirplane`). */
    spacesReachable: () -> Boolean = { true },
    /** Message actions, archive and trash without the filter row (ERI Brain's Chat tab, SPEC §403). */
    private val fullActions: Boolean = filters,
) : ChatBackend {
    override val supportsFilters: Boolean get() = filters

    /** Work spaces (SPEC §404): one space «Acme» with two projects, and two work chats in the list. */
    override val spaces: io.github.enricof64.eri.chatui.spaces.FixtureSpacesBackend? =
        if (filters) io.github.enricof64.eri.chatui.spaces.FixtureSpacesBackend(spacesReachable) else null

    override val panel: io.github.enricof64.eri.chatui.panel.PanelBackend? =
        if (filters) io.github.enricof64.eri.chatui.panel.FixturePanelBackend() else null

    override suspend fun conversations(filter: ChatListFilter): List<HistoryConversation> =
        if (!filters) conversations() else (created + chats + FIXTURE_FILTER_CHATS).filter { cv ->
            filter == ChatListFilter.ALL || cv.effectiveCategory == filter.category || (filter == ChatListFilter.VOICE && cv.voice)
        }.sortedByDescending { it.pinned }

    override suspend fun search(query: String, filter: ChatListFilter): List<HistoryConversation> =
        conversations(filter).filter { it.title.contains(query, ignoreCase = true) || it.preview.contains(query, ignoreCase = true) }

    override suspend fun conversations(q: String?, view: ChatListView): List<HistoryConversation> =
        (if (q.isNullOrBlank()) conversations(view.filter) else search(q, view.filter)).filter { cv ->
            (view.category == null || cv.effectiveCategory == view.category) && io.github.enricof64.eri.shared.history.AgentFilter.matches(cv, view.agents) && when (view.scope) {
                io.github.enricof64.eri.shared.history.ConversationScope.MINE -> !cv.shared
                io.github.enricof64.eri.shared.history.ConversationScope.SHARED -> cv.shared
                io.github.enricof64.eri.shared.history.ConversationScope.ALL -> true
            }
        }

    /** Older pages of [FIXTURE_HISTORY_CHAT]: 40 messages at a time, newest first, as the server pages them. */
    override suspend fun older(id: String, beforeSeq: Int?): io.github.enricof64.eri.shared.history.MessagePage {
        val all = historyMessages()
        val upTo = (beforeSeq ?: Int.MAX_VALUE)
        val older = all.filter { it.seq < upTo }
        val page = older.takeLast(HISTORY_PAGE)
        return io.github.enricof64.eri.shared.history.MessagePage(page, hasMore = older.size > page.size, nextBeforeSeq = page.firstOrNull()?.seq)
    }

    /** «Continue as a chat» in a screenshot run: a new chat holding the quick requests. */
    override suspend fun promote(id: String, request: io.github.enricof64.eri.shared.history.PromoteRequest): HistoryConversation {
        val src = (created + chats + FIXTURE_FILTER_CHATS).firstOrNull { it.id == id } ?: throw IllegalStateException("no such chat")
        val moved = src.copy(id = "$id-chat", category = "chat", channel = "app", readOnly = false)
        created.add(0, moved)
        return moved
    }

    private fun historyMessages(): List<HistoryMessage> = (1..HISTORY_COUNT).map { n ->
        val user = n % 2 == 1
        HistoryMessage(id = "h$n", parentId = if (n == 1) null else "h${n - 1}", seq = n, role = if (user) "user" else "assistant",
            content = if (user) "Question number ${(n + 1) / 2} about the move to the new flat." else "Answer number ${n / 2}: here is what I would do first.",
            replyTo = if (n == HISTORY_COUNT - 1) io.github.enricof64.eri.shared.history.ReplyRef(id = "h5", role = "user", excerpt = "Question number 3 about the move to the new flat.") else null)
    }

    override val artifacts: io.github.enricof64.eri.chatui.artifacts.ArtifactSource? =
        if (filters) io.github.enricof64.eri.chatui.artifacts.FixtureArtifactSource() else null

    private val mail = FixtureMailApi(mailState)
    override suspend fun mailCards(): MailCardApi = mail

    /** «Link folder» in a screenshot run: a small Nextcloud tree. */
    override suspend fun folders(owner: String?, path: String?, query: String?, provider: String?): io.github.enricof64.eri.shared.history.FolderListing {
        val tree = mapOf(
            "/" to listOf("Documents", "Photos", "Work"),
            "/Documents" to listOf("Contracts", "Invoices", "Taxes"),
            "/Work" to listOf("Clients", "Notes"),
        )
        val providers = listOf(io.github.enricof64.eri.shared.history.FolderProvider(io.github.enricof64.eri.shared.history.KnowledgeFolder.PROVIDER_NEXTCLOUD, true))
        val p = io.github.enricof64.eri.shared.history.FolderPicker.normalize(path)
        val names = if (!query.isNullOrBlank()) tree.flatMap { (parent, kids) -> kids.map { (if (parent == "/") "" else parent) + "/" + it } }
            .filter { it.substringAfterLast('/').contains(query, ignoreCase = true) }.map { it.substringAfterLast('/') to it }
        else (tree[p] ?: emptyList()).map { it to (if (p == "/") "" else p) + "/" + it }
        return io.github.enricof64.eri.shared.history.FolderListing(
            provider = provider ?: io.github.enricof64.eri.shared.history.KnowledgeFolder.PROVIDER_NEXTCLOUD, configured = true, path = p,
            parent = io.github.enricof64.eri.shared.history.FolderPicker.parentOf(p),
            folders = names.map { (n, full) -> io.github.enricof64.eri.shared.history.FolderItem(n, full) }, providers = providers,
        )
    }

    /** Dictation in a screenshot run: the words «said» into the (canned) microphone, in the phone's language. */
    override suspend fun transcribe(wav: ByteArray, lang: String?): String =
        if (lang == "it") "Ricordami di prenotare il dentista per giovedì mattina." else "Remind me to book the dentist for Thursday morning."

    private val created = mutableListOf<HistoryConversation>()
    /** The turns stored for the chats created here, as the server would keep them. */
    private val stored = mutableMapOf<String, MutableList<HistoryMessage>>()

    /** The fixture chats as edited here (pin, rename, archive, delete work in memory). */
    private val chats = FIXTURE_CHATS.toMutableList()
    private val archivedChats = mutableListOf(HistoryConversation(id = "fx-archived-1", title = "Old trip ideas", preview = "A list of places for the autumn.", archived = true, updatedAt = ago(5 * 86400L)))
    private val trashed = mutableListOf(
        io.github.enricof64.eri.shared.history.TrashedConversation(id = "fx-trash-1", title = "Recipe for the dinner", deletedAt = ago(0), purgeAfter = ago(-20 * 86400L)),
        io.github.enricof64.eri.shared.history.TrashedConversation(id = "fx-trash-2", title = "", deletedAt = ago(0), purgeAfter = ago(-3 * 86400L)),
    )
    private var prefs = io.github.enricof64.eri.shared.history.ChatPrefs(showThinking = true, reasoningDefault = false)

    override val supportsLibrary: Boolean get() = fullActions

    override suspend fun webUrl(): String? = panel?.webUrl() ?: if (fullActions) "https://eri.example" else null
    override suspend fun archivedConversations() = archivedChats.toList()
    override suspend fun trash() = io.github.enricof64.eri.shared.history.ChatTrashPage(30, trashed.toList())
    override suspend fun restoreFromTrash(id: String): HistoryConversation {
        val t = trashed.firstOrNull { it.id == id } ?: throw IllegalStateException("no such chat")
        trashed.remove(t)
        return HistoryConversation(id = t.id, title = t.title).also { chats.add(0, it) }
    }
    override suspend fun purgeFromTrash(id: String) { trashed.removeAll { it.id == id } }
    override suspend fun emptyTrash() { trashed.clear() }
    override suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs): io.github.enricof64.eri.shared.history.ChatPrefs {
        val cur = this.prefs
        this.prefs = cur.copy(
            reasoningDefault = prefs.reasoningDefault ?: cur.reasoningDefault,
            reasoningLevel = prefs.reasoningLevel?.ifEmpty { null } ?: cur.reasoningLevel.takeIf { prefs.reasoningLevel == null },
            defaultModel = prefs.defaultModel?.ifEmpty { null } ?: cur.defaultModel.takeIf { prefs.defaultModel == null },
        )
        return this.prefs
    }

    override suspend fun conversations(): List<HistoryConversation> = (created + chats).sortedByDescending { it.pinned }

    override suspend fun patch(id: String, patch: io.github.enricof64.eri.shared.history.ConversationPatch): HistoryConversation {
        val all = created + chats + archivedChats
        val cv = all.firstOrNull { it.id == id } ?: throw IllegalStateException("no such chat")
        val n = cv.copy(title = patch.title ?: cv.title, pinned = patch.pinned ?: cv.pinned, archived = patch.archived ?: cv.archived,
            agentId = when (val t = patch.agent) {
                null -> cv.agentId
                io.github.enricof64.eri.shared.history.AgentTarget.None -> null
                is io.github.enricof64.eri.shared.history.AgentTarget.Use -> t.agentId
            },
            knowledgeFolders = patch.knowledgeFolders ?: cv.knowledgeFolders,
            projectId = when (val t = patch.project) {
                null -> cv.projectId
                io.github.enricof64.eri.shared.history.ProjectTarget.None -> null
                is io.github.enricof64.eri.shared.history.ProjectTarget.Into -> t.projectId
            })
        created.indexOfFirst { it.id == id }.takeIf { it >= 0 }?.let { created[it] = n }
        chats.indexOfFirst { it.id == id }.takeIf { it >= 0 }?.let { chats[it] = n }
        archivedChats.indexOfFirst { it.id == id }.takeIf { it >= 0 }?.let { archivedChats[it] = n }
        if (n.archived && archivedChats.none { it.id == id }) { created.removeAll { it.id == id }; chats.removeAll { it.id == id }; archivedChats.add(0, n) }
        if (!n.archived && archivedChats.any { it.id == id }) { archivedChats.removeAll { it.id == id }; chats.add(0, n) }
        return n
    }

    override suspend fun regenerate(id: String) {
        val turns = stored.getOrPut(id) { page(id).messages.toMutableList() }
        val last = turns.lastOrNull { it.role == "assistant" } ?: return
        turns[turns.indexOf(last)] = last.copy(content = "Here is another take: " + last.content.take(120))
    }

    override suspend fun chatModels() = FIXTURE_MODELS

    /** SPEC §712: two image models, the second billed (invented ids). */
    override suspend fun imageModels() = io.github.enricof64.eri.shared.history.ImageModelOffer(
        enabled = true, default = "img-fast",
        models = listOf(
            io.github.enricof64.eri.shared.history.ImageModelInfo(id = "img-fast", label = "Fast image - local", isDefault = true),
            io.github.enricof64.eri.shared.history.ImageModelInfo(id = "img-quality", label = "Quality image - API", paid = true),
        ),
    )

    // SPEC §381: a screenshot run can open FIXTURE_BRANCH_CHAT to see the «1/2» switcher and a quoted reply
    override val supportsMessageActions: Boolean get() = fullActions

    private var otherBranch = false

    override suspend fun switchBranch(id: String, messageId: String): ConversationPage {
        if (id == FIXTURE_BRANCH_CHAT) otherBranch = messageId.startsWith("b")
        return page(id)
    }

    // SPEC 391: «Not right», export and second opinion in a screenshot run (all in memory)
    private val reports = mutableMapOf<String, io.github.enricof64.eri.shared.history.ChatFeedback>()

    override suspend fun feedback(id: String, messageId: String) = reports[messageId]

    override suspend fun sendFeedback(id: String, messageId: String, note: String): io.github.enricof64.eri.shared.history.ChatFeedback {
        val report = io.github.enricof64.eri.shared.history.ChatFeedback(
            id = "fx-report-$messageId", status = "done", note = note,
            verdict = io.github.enricof64.eri.shared.history.FeedbackVerdict(
                whatWentWrong = "The answer gave a figure that is not in the cited document.", cause = "The search returned an older version of the file.",
                evidence = listOf("source 1 is dated before the last edit"), category = "retrieval", severity = "medium", confidence = "medium",
                fix = "Search again with the document's name and read the latest version."),
            ticketSkipped = "no_project",
        )
        reports[messageId] = report
        return report
    }

    override suspend fun exportMarkdown(id: String): String {
        val p = page(id)
        return "# " + p.conversation.title.ifBlank { "Chat" } + "\n\n" + p.messages.joinToString("\n\n") { m ->
            "**" + (if (m.role == "user") "You" else "ERI") + "**\n\n" + m.content
        } + "\n"
    }

    override suspend fun secondOpinion(id: String, model: String, question: String): io.github.enricof64.eri.shared.history.SecondOpinionResult {
        val turns = stored.getOrPut(id) { page(id).messages.toMutableList() }
        val label = FIXTURE_MODELS.results.firstOrNull { it.id == model }?.label ?: model
        val text = "Second opinion ($label): the answer above is reasonable; I would add one caveat about the dates."
        turns += HistoryMessage(id = "$id-so${turns.size}", parentId = turns.lastOrNull()?.id, seq = turns.size + 1, role = "assistant", content = text)
        return io.github.enricof64.eri.shared.history.SecondOpinionResult(messageId = turns.last().id, text = text, model = model, label = label)
    }

    // SPEC §312: a screenshot run can open FIXTURE_APPROVAL_CHAT to see the grouped approval card (five requests, one higher risk)
    override val supportsApprovals: Boolean get() = true

    override suspend fun pendingApprovals(conversationId: String) = when (conversationId) {
        FIXTURE_APPROVAL_CHAT -> FIXTURE_APPROVAL_CARDS
        FIXTURE_APPROVAL_SINGLE_CHAT -> listOf(FIXTURE_APPROVAL_SINGLE)
        else -> emptyList()
    }

    override suspend fun decideBatch(request: io.github.enricof64.eri.shared.model.BatchRequest) =
        io.github.enricof64.eri.shared.model.BatchResponse(request.batchId, request.groupId,
            results = request.items.map { io.github.enricof64.eri.shared.model.BatchItemResult(it.id, if (it.decision == "approve") "approved" else "denied", if (it.decision == "approve") "approved" else "denied") })

    override suspend fun chatPrefs() = prefs

    override suspend fun paidUsage(conversationId: String) = io.github.enricof64.eri.shared.history.PaidUsage(
        total = io.github.enricof64.eri.shared.history.PaidAmount(0.0124, "USD"))

    override suspend fun condense(id: String) = io.github.enricof64.eri.shared.history.CondenseResult(
        condensed = true, droppedTurns = 6, keptTurns = 2,
        context = FIXTURE_CONTEXT.copy(usedTokens = 21_300, condensations = 1, condensed = true))

    override suspend fun delete(id: String) {
        (created + chats).firstOrNull { it.id == id }?.let { trashed.add(0, io.github.enricof64.eri.shared.history.TrashedConversation(id = it.id, title = it.title, deletedAt = ago(0), purgeAfter = ago(-30 * 86400L))) }
        created.removeAll { it.id == id }; chats.removeAll { it.id == id }
    }

    override suspend fun page(id: String): ConversationPage {
        val cv = (created + chats + FIXTURE_CHATS + FIXTURE_FILTER_CHATS).firstOrNull { it.id == id } ?: HistoryConversation(id = id, title = "Chat")
        val messages = stored[id] ?: when (id) {
            FIXTURE_LONG_CHAT -> listOf(
                HistoryMessage(id = "m1", seq = 1, role = "user", content = "Show me a small Kotlin example, a checklist and a comparison table."),
                HistoryMessage(id = "m2", parentId = "m1", seq = 2, role = "assistant", content = answer, sources = FIXTURE_SOURCES),
            )
            FIXTURE_MAIL_CHAT -> listOf(
                HistoryMessage(id = "e1", seq = 1, role = "user", content = "Write to Anna Example asking if Saturday dinner still works, and send it."),
                HistoryMessage(id = "e2", parentId = "e1", seq = 2, role = "assistant", content = "I prepared the email. Check it and press Send.",
                    mailCard = FIXTURE_MAIL_REF),
            )
            FIXTURE_BRANCH_CHAT -> if (otherBranch) listOf(
                HistoryMessage(id = "b1", seq = 1, role = "user", content = "Suggest a name for a small harbour bakery.",
                    siblings = io.github.enricof64.eri.shared.history.MessageSiblings(listOf("a1", "b1"), 1)),
                HistoryMessage(id = "b2", parentId = "b1", seq = 2, role = "assistant", content = "How about «Salt and Flour»?"),
            ) else listOf(
                HistoryMessage(id = "a1", seq = 1, role = "user", content = "Suggest a name for a small lighthouse cafe.",
                    siblings = io.github.enricof64.eri.shared.history.MessageSiblings(listOf("a1", "b1"), 0)),
                HistoryMessage(id = "a2", parentId = "a1", seq = 2, role = "assistant", content = "«The Last Lamp» has a nice ring."),
                HistoryMessage(id = "a3", parentId = "a2", seq = 3, role = "user", content = "Shorter, please.",
                    replyTo = io.github.enricof64.eri.shared.history.ReplyRef(id = "a2", role = "assistant", excerpt = "«The Last Lamp» has a nice ring.")),
                HistoryMessage(id = "a4", parentId = "a3", seq = 4, role = "assistant", content = "«Lamp & Cup».",
                    siblings = io.github.enricof64.eri.shared.history.MessageSiblings(listOf("a4", "a5"), 0)),
            )
            FIXTURE_ASK_CHAT -> listOf(
                HistoryMessage(id = "k1", seq = 1, role = "user", content = "Plan a weekend away for us."),
                HistoryMessage(id = "k2", parentId = "k1", seq = 2, role = "assistant", content = "Happy to. One quick question first.",
                    ask = io.github.enricof64.eri.shared.history.AskRequest("ask_fx1", listOf(io.github.enricof64.eri.shared.history.AskQuestion(
                        "Pace", "Which pace do you prefer?",
                        listOf(io.github.enricof64.eri.shared.history.AskOption("Relaxed"), io.github.enricof64.eri.shared.history.AskOption("Busy"), io.github.enricof64.eri.shared.history.AskOption("A mix")),
                        allowOther = true, multi = false)))),
            )
            FIXTURE_ASK_MULTI_CHAT -> listOf(
                HistoryMessage(id = "q1", seq = 1, role = "user", content = "Help me choose a trip."),
                HistoryMessage(id = "q2", parentId = "q1", seq = 2, role = "assistant", content = "A few questions so I get it right.",
                    ask = io.github.enricof64.eri.shared.history.AskRequest("ask_fx2", listOf(
                        io.github.enricof64.eri.shared.history.AskQuestion("Pace", "Which pace?",
                            listOf(io.github.enricof64.eri.shared.history.AskOption("Relaxed", "Few stops, long meals"), io.github.enricof64.eri.shared.history.AskOption("Busy", "As much as fits")),
                            allowOther = true, multi = false),
                        io.github.enricof64.eri.shared.history.AskQuestion("Interests", "What would you like to see?",
                            listOf(io.github.enricof64.eri.shared.history.AskOption("Museums"), io.github.enricof64.eri.shared.history.AskOption("Food"), io.github.enricof64.eri.shared.history.AskOption("Views")),
                            allowOther = true, multi = true)))),
            )
            io.github.enricof64.eri.chatui.artifacts.ArtifactFixtures.CHAT -> io.github.enricof64.eri.chatui.artifacts.ArtifactFixtures.messages()
            io.github.enricof64.eri.chatui.phone.PhoneFixtures.CHAT -> io.github.enricof64.eri.chatui.phone.PhoneFixtures.messages(kotlin.time.Clock.System.now().epochSeconds.toDouble())
            FIXTURE_HISTORY_CHAT -> historyMessages().takeLast(HISTORY_PAGE)
            else -> listOf(
                HistoryMessage(id = "$id-1", seq = 1, role = "user", content = cv.title),
                HistoryMessage(id = "$id-2", parentId = "$id-1", seq = 2, role = "assistant", content = "Sure. " + cv.preview),
            )
        }
        val more = id == FIXTURE_HISTORY_CHAT && stored[id] == null
        return ConversationPage(cv, messages, hasMore = more, nextBeforeSeq = if (more) messages.firstOrNull()?.seq else null, context = FIXTURE_CONTEXT)
    }

    override suspend fun create(): HistoryConversation =
        HistoryConversation(id = "fx-new-${created.size + 1}", title = "").also { created.add(0, it) }

    override suspend fun create(body: io.github.enricof64.eri.shared.history.ConversationCreate): HistoryConversation {
        val work = body.visibility != null
        val c = create().copy(
            knowledgeFolders = body.knowledgeFolders.orEmpty(), projectId = body.projectId, visibility = body.visibility,
            spaceId = if (work) io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE else null,
            space = if (work) io.github.enricof64.eri.shared.history.SpaceRef(io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE, io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_NAME) else null,
        )
        created[0] = c
        return c
    }

    override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = FixtureTransport()

    // SPEC §400: timer cards and the cited document with its PDF (the fixture chat `fx-phone`)
    override val supportsTimers: Boolean get() = filters
    override val supportsSources: Boolean get() = filters
    override suspend fun timerAction(id: String, action: String) =
        io.github.enricof64.eri.shared.history.ChatTimer(id = id, label = "Tea", durationS = 300, state = io.github.enricof64.eri.shared.history.ChatTimer.CANCELLED, phone = true)
    override suspend fun document(docId: String, userId: String?) = io.github.enricof64.eri.chatui.phone.PhoneFixtures.document()
    override suspend fun documentFile(fileUrl: String): ByteArray = io.github.enricof64.eri.chatui.phone.PhoneFixtures.pdf()

    private suspend fun store(conversationId: String?, text: String) {
        val id = conversationId ?: return
        // the ask chats keep their stored first turns, so the reply lands under the card
        val turns = stored.getOrPut(id) { if (id.startsWith(FIXTURE_ASK_CHAT)) page(id).messages.toMutableList() else mutableListOf() }
        val n = turns.size
        turns += HistoryMessage(id = "$id-$n", parentId = turns.lastOrNull()?.id, seq = n + 1, role = "user", content = text)
        turns += HistoryMessage(id = "$id-${n + 1}", parentId = "$id-$n", seq = n + 2, role = "assistant", content = answer)
        val i = created.indexOfFirst { it.id == id }
        if (i >= 0 && created[i].title.isBlank()) created[i] = created[i].copy(title = text.take(40), preview = answer.take(80))
    }

    private inner class FixtureTransport : AssistTransport {
        private val channel = Channel<AssistFrame>(Channel.UNLIMITED)
        override val incoming: Flow<AssistFrame> = channel.receiveAsFlow()

        override suspend fun send(message: ClientMessage) {
            if (message !is ClientMessage.Text) return
            val t = message.turnId
            channel.send(AssistFrame.Message(ServerMessage.Status(t, "Searching the notes…")))
            delay(pieceDelayMs * 6)
            for (piece in answer.chunked(PIECE)) {
                channel.send(AssistFrame.Message(ServerMessage.TextDelta(t, piece)))
                delay(pieceDelayMs)
            }
            channel.send(AssistFrame.Message(ServerMessage.TextDone(t, answer)))
            store(message.conversationId, message.text)
            channel.send(AssistFrame.Message(ServerMessage.Done(t, conversationId = message.conversationId, messageId = "fx-a-$t", context = FIXTURE_CONTEXT)))
        }

        override suspend fun sendAudio(pcm: ByteArray) = Unit
        override suspend fun close() { channel.close() }
    }

    companion object {
        const val FIXTURE_LONG_CHAT = "fx-long"
        /** 120 messages, 40 at a time; its last question quotes the third one (SPEC §390). */
        const val FIXTURE_HISTORY_CHAT = "fx-history"
        private const val HISTORY_COUNT = 120
        private const val HISTORY_PAGE = 40
        const val FIXTURE_MAIL_CHAT = "fx-mail"
        /** Not in the list: opened by id in a screenshot run (SPEC §312 grouped approval card). */
        const val FIXTURE_APPROVAL_CHAT = "fx-approvals"
        /** Not in the list: one request that is not part of a group, with «allow for this session» (SPEC 612). */
        const val FIXTURE_APPROVAL_SINGLE_CHAT = "fx-approval-single"
        /** Not in the list: a question with two versions, an answer with two, and a quoted reply (SPEC §381). */
        const val FIXTURE_BRANCH_CHAT = "fx-branches"
        /** Not in the list: an answer with a one-question card (tap a chip to reply) and one with two questions (SPEC 391). */
        const val FIXTURE_ASK_CHAT = "fx-ask"
        const val FIXTURE_ASK_MULTI_CHAT = "fx-ask-multi"
    /** One invented request of ERI's browser, alone, with the second «allow … for this session» approve. */
    val FIXTURE_APPROVAL_SINGLE = io.github.enricof64.eri.shared.model.ApprovalCard(
        id = "a".repeat(32), kind = "mcp", title = "Open example.org/orders", agent = "ERI browser",
        paramsText = "action: click\nelement: Download invoice", status = "pending", expires = kotlin.time.Clock.System.now().epochSeconds + 600.0, canApprove = true,
        nonce = "b".repeat(32), remember = "Allow example.org for this session", conversationId = FIXTURE_APPROVAL_SINGLE_CHAT,
    )

    /** Five invented book requests of one group, the fourth with a price (higher risk). */
    val FIXTURE_APPROVAL_CARDS = (1..5).map { n ->
        io.github.enricof64.eri.shared.model.ApprovalCard(
            id = n.toString(16).padStart(32, '0'), kind = "mcp", title = listOf("Harbor Lights", "The Quiet Orchard", "Salt and Iron", "Paper Moons", "Night Ferry")[n - 1],
            agent = "ERI media", paramsText = "author: Example Author $n\nyear: ${2010 + n}" + if (n == 4) "\nprice: 12.50" else "",
            status = "pending", expires = 4_000_000_000.0, canApprove = true, nonce = (n + 1000).toString(16).padStart(32, '0'),
            groupId = "9".repeat(24), groupTitle = "Request book", risk = if (n == 4) "higher" else "normal", fingerprint = "f".repeat(16),
            conversationId = FIXTURE_APPROVAL_CHAT,
        )
    }

        /** Invented registry: two models of the person's own server, an API model of a shared key, one unavailable. */
        private val OPTIONS = listOf("off", "low", "medium", "high")
        val FIXTURE_MODELS = io.github.enricof64.eri.shared.history.CodeModelList(
            results = listOf(
                io.github.enricof64.eri.shared.history.CodeModelInfo(id = "main-27b", label = "Main 27B - local", supportsThinking = true,
                    reasoningOptions = OPTIONS, reasoningLevels = listOf("low", "medium", "high"), defaultReasoning = "off", isDefault = true),
                io.github.enricof64.eri.shared.history.CodeModelInfo(id = "vision-31b", label = "Vision 31B - local", vision = true),
                io.github.enricof64.eri.shared.history.CodeModelInfo(id = "api-large", label = "Large API model - API", paid = true, cloud = true,
                    vendor = "anthropic", key = "space", supportsThinking = true, reasoningLevels = listOf("low", "medium", "high", "max"),
                    reasoningOptions = listOf("off", "low", "medium", "high", "max"), defaultReasoning = "off"),
                io.github.enricof64.eri.shared.history.CodeModelInfo(id = "api-nokey", label = "No key API model - API", paid = true, cloud = true,
                    available = false, reason = "no key"),
            ),
            auto = io.github.enricof64.eri.shared.history.ModelThinking(supportsThinking = true, reasoningLevels = listOf("low", "medium", "high"),
                reasoningOptions = OPTIONS, defaultReasoning = "off"),
            defaultModel = io.github.enricof64.eri.shared.history.CodeModelInfo(id = "main-27b", label = "Main 27B - local", supportsThinking = true,
                reasoningOptions = OPTIONS, reasoningLevels = listOf("low", "medium", "high"), defaultReasoning = "off", isDefault = true),
        )
        val FIXTURE_CONTEXT = io.github.enricof64.eri.shared.history.ChatContext(usedTokens = 86_400, windowTokens = 122_880, condenseAt = 0.75)
        /** Invented sources (example.org): the «Sources» row under the long answer. */
        val FIXTURE_SOURCES = listOf(
            io.github.enricof64.eri.shared.history.ChatSource(n = 1, title = "Kotlin documentation: functions", url = "https://example.org/kotlin/functions", domain = "example.org"),
            io.github.enricof64.eri.shared.history.ChatSource(n = 2, title = "Style guide", url = "https://example.org/style", domain = "example.org"),
        )

        /** Invented ids: valid in shape, matching nothing real. */
        val FIXTURE_MAIL_REF = MailCardRef("mc_" + "a".repeat(32), "b".repeat(32))
        private const val PIECE = 14

        val FIXTURE_CHATS = listOf(
            HistoryConversation(id = FIXTURE_LONG_CHAT, title = "Kotlin example and checklist", preview = "A small Kotlin example, a checklist and a comparison table.", updatedAt = ago(600)),
            HistoryConversation(id = FIXTURE_MAIL_CHAT, title = "Dinner on Saturday", preview = "I prepared the email. Check it and press Send.", updatedAt = ago(1800)),
            HistoryConversation(id = "fx-trip", title = "Weekend in the mountains", preview = "Pack layers, check the trail report and leave early.", updatedAt = ago(7200)),
            HistoryConversation(id = "fx-bills", title = "Utilities this month", preview = "Electricity is slightly up, water is flat.", updatedAt = ago(100_000)),
        )

        /** Added when the fixture shows the filter row: a spoken chat and an ERI Code session. */
        val FIXTURE_FILTER_CHATS = listOf(
            HistoryConversation(id = "fx-voice", title = "Quick question while driving", preview = "What is the weather like tomorrow?", updatedAt = ago(3000),
                channel = "assistant", voice = true),
            HistoryConversation(id = io.github.enricof64.eri.chatui.artifacts.ArtifactFixtures.CHAT, title = "Artifacts in the chat", preview = "A timer, a chart and a budget card.", updatedAt = ago(900)),
            HistoryConversation(id = "fx-code", title = "Fix the login redirect", preview = "Session in the web repository.", updatedAt = ago(5400), channel = "code",
                code = io.github.enricof64.eri.shared.history.CodeLink(sessionId = "fx-code-1", path = "acme-sync", mode = "worktree")),
            // SPEC §390: what the polished list shows: a pinned chat, one that is answering, a shared one, a read-only API one, a long one
            HistoryConversation(id = "fx-pinned", title = "Shopping list for the week", preview = "Milk, eggs, spinach, lemons.", updatedAt = ago(40_000), pinned = true,
                agentId = "a-chef"),
            HistoryConversation(id = "fx-running", title = "Summarising the lease", preview = "Reading the contract, 12 pages.", updatedAt = ago(20), running = true),
            HistoryConversation(id = "fx-shared", title = "Summer holiday plan", preview = "Flights are booked, the flat is still open.", updatedAt = ago(4000),
                shared = true, owner = "Chiara", readOnly = true),
            HistoryConversation(id = "fx-api", title = "Nightly report", preview = "Three jobs finished, one retried.", updatedAt = ago(30_000), channel = "api", category = "api"),
            // SPEC §404: two chats of the work space «Acme»: one shared with its project, one private to its author
            HistoryConversation(id = "fx-work-shared", title = "Launch plan review", preview = "The checklist is two items short.", updatedAt = ago(1500),
                spaceId = io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE, visibility = "project",
                space = io.github.enricof64.eri.shared.history.SpaceRef(io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE, io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_NAME)),
            HistoryConversation(id = "fx-work-private", title = "Draft of the board note", preview = "Only I see this one.", updatedAt = ago(6000),
                spaceId = io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE, visibility = "private",
                space = io.github.enricof64.eri.shared.history.SpaceRef(io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE, io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_NAME)),
            HistoryConversation(id = FIXTURE_HISTORY_CHAT, title = "Moving to the new flat", preview = "Answer number 60: here is what I would do first.", updatedAt = ago(2500)),
        )

        private fun ago(seconds: Long): Double = (kotlin.time.Clock.System.now().epochSeconds - seconds).toDouble()

        val FIXTURE_ANSWER = """
Here is a small example, then a checklist and a comparison.

## A tiny Kotlin function

```kotlin
fun greet(name: String?): String {
    val who = name?.trim().orEmpty().ifEmpty { "there" }
    return "Hello, ${'$'}who!"
}
```

It trims the input and falls back to a default when it is empty.

## Checklist

- Write the function
- Add a test for the empty case
  - and one for whitespace only
- Run the build

1. First, run the tests
2. Then ship it

## Comparison

| Option | Speed | Memory |
|--------|-------|--------|
| Plain list | fast | low |
| Sequence | lazy | lowest |
| Flow | async | medium |

| Level | Effort | Notes |
|-------|--------|-------|
| low | 1 | Quick answers, no planning needed |
| medium | 2 | Reasons a little before it answers, `fits` most chats |
| high | 3 | Works through a long problem step by step and double-checks the result before replying |

> A short quote to check the block style, with **bold**, *italic* and `inline code`.

That is all: ask me if you want the same in Swift.
""".trimIndent()
    }
}
