// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MemoryReasoningStore
import io.github.enricof64.eri.chat.conversation.ReasoningStore
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.AttachmentLoad
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.MessageSiblings
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import io.github.enricof64.eri.chat.conversation.allReady
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class ConversationViewModelTest {

    private val history = FakeHistory()
    private val cache = InMemoryChatCache()
    private val bus = ConversationBus()
    private val sockets = mutableListOf<FakeSocket>()
    private val hellos = mutableListOf<ClientMessage.Hello>()
    private var nextSocket: () -> FakeSocket = { FakeSocket() }

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private var reasoningStore: ReasoningStore = MemoryReasoningStore()

    /** The reads the view model asked for, a gate that holds them (a slow provider) and the names that cannot be read. */
    private val reads = mutableListOf<String>()
    private var readGate: kotlinx.coroutines.CompletableDeferred<Unit>? = null
    private val unreadable = mutableSetOf<String>()

    private val decisions = mutableListOf<Triple<String, String, String>>()
    private val remembered = mutableListOf<String>()

    private fun vm(reasoningModel: String? = "model-deep") = ConversationViewModel(
        source = history,
        cache = cache,
        bus = bus,
        connect = { h -> hellos += h; nextSocket().also { sockets += it; it.send(h) } },
        // the app's hello WITHOUT client: the view model must add it
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a ->
            reads += a.id
            readGate?.await()
            if (a.name in unreadable) error("cannot open")
            AttachmentBytes(a.name, a.mime, ByteArray((a.size ?: 0).toInt()) { 7 })
        },
        reasoningModel = reasoningModel,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        reasoningStore = reasoningStore,
        decideApproval = { id, decision, nonce, remember ->
            decisions += Triple(id, decision, nonce)
            if (remember) remembered += id
            io.github.enricof64.eri.shared.model.ApprovalRequest(id = id, status = if (decision == "approve") "approved" else "denied")
        },
    )

    @Test fun anApprovalAskedInThisChatShowsAsACardAndIsDecidedHere() = runTest {
        val v = vm()
        v.send("import the films")
        val cid = v.state.value.conversation!!.id
        val aid = "e".repeat(32)
        sockets.last().emit(ServerMessage.ApprovalRequested(cid, io.github.enricof64.eri.shared.model.ApprovalCard(
            id = aid, title = "ERI wants to import", status = "pending", expires = 4e9, canApprove = true, nonce = "f".repeat(32))))
        assertEquals(listOf(aid), v.approvals.value.cards.map { it.id })
        v.decideApproval(aid, approve = false)
        assertEquals(Triple(aid, "deny", "f".repeat(32)), decisions.single())
        assertTrue(v.approvals.value.cards.isEmpty(), "a resolved card leaves the fixed area")
        sockets.last().emit(ServerMessage.ApprovalRequested(cid, io.github.enricof64.eri.shared.model.ApprovalCard(
            id = aid, status = "pending", expires = 4e9)))
        assertTrue(v.approvals.value.cards.isEmpty(), "pending replay cannot revive the resolved card")
        // leaving to a new chat: the server is told nothing is on screen, the cards go
        v.newChat()
        assertTrue(v.approvals.value.cards.isEmpty())
        assertTrue(sockets.last().sent.any { it is ClientMessage.View && !it.visible })
    }

    @Test fun allowForTheSessionIsSentOnlyWhenTheCardOffersIt() = runTest {
        // SPEC §157.3: ERI's browser asks with «Consenti su … per questa sessione»
        val v = vm()
        v.send("compila il modulo")
        val cid = v.state.value.conversation!!.id
        val offered = "e".repeat(32)
        val plain = "d".repeat(32)
        sockets.last().emit(ServerMessage.ApprovalRequested(cid, io.github.enricof64.eri.shared.model.ApprovalCard(
            id = offered, status = "pending", expires = 4e9, canApprove = true, nonce = "f".repeat(32),
            remember = "Consenti su shop.example per questa sessione")))
        sockets.last().emit(ServerMessage.ApprovalRequested(cid, io.github.enricof64.eri.shared.model.ApprovalCard(
            id = plain, status = "pending", expires = 4e9, canApprove = true, nonce = "c".repeat(32))))
        v.decideApproval(plain, approve = true, remember = true)
        v.decideApproval(offered, approve = true, remember = true)
        assertEquals(listOf(offered), remembered)
        assertEquals(listOf(plain, offered), decisions.map { it.first })
    }

    @Test fun aChatOpenedWithoutASocketShowsItsPendingCards() = runTest {
        // «Apri» on an approval notification, or a chat reopened after a turn that
        // ended in the background: REST only, no socket to replay the card (SPEC §47.2)
        val aid = "a".repeat(32)
        history.conversations["c1"] = conv("c1")
        history.pendingCards["c1"] = listOf(io.github.enricof64.eri.shared.model.ApprovalCard(
            id = aid, title = "Media chiede conferma", status = "pending", expires = 4e9, canApprove = true,
            nonce = "b".repeat(32), conversationId = "c1"))
        history.pendingCards["other"] = listOf(io.github.enricof64.eri.shared.model.ApprovalCard(
            id = "c".repeat(32), status = "pending", expires = 4e9, conversationId = "other"))
        val v = vm()
        v.open("c1")
        assertTrue(sockets.isEmpty(), "opening a chat opens no socket")
        assertEquals(listOf(aid), v.approvals.value.cards.map { it.id })
        assertTrue(v.approvals.value.cards.single().actionable(0), "Approva/Nega right in the chat")
        v.decideApproval(aid, approve = true)
        assertEquals(Triple(aid, "approve", "b".repeat(32)), decisions.single())
        // a request asked while the app was away: back in the foreground, still no socket
        val later = "d".repeat(32)
        history.pendingCards["c1"] = listOf(io.github.enricof64.eri.shared.model.ApprovalCard(
            id = later, status = "pending", expires = 4e9, canApprove = true, nonce = "e".repeat(32), conversationId = "c1"))
        v.onBackground()
        v.onForeground()
        assertEquals(listOf(later), v.approvals.value.cards.filter { it.status == "pending" }.map { it.id })
        // a server that cannot list them changes nothing
        history.offline = true
        v.onForeground()
        assertEquals(listOf(later), v.approvals.value.cards.filter { it.status == "pending" }.map { it.id })
    }

    @Test fun comingBackWithALiveSocketAlsoRefreshesPendingCards() = runTest {
        val v = vm()
        v.send("hello")
        val cid = v.state.value.conversation!!.id
        val aid = "a".repeat(32)
        history.pendingCards[cid] = listOf(io.github.enricof64.eri.shared.model.ApprovalCard(
            id = aid, status = "pending", expires = 4e9, canApprove = true, nonce = "b".repeat(32), conversationId = cid))
        v.onBackground()
        v.onForeground()
        assertEquals(listOf(aid), v.approvals.value.cards.map { it.id })
        // asked again: merged by id, never duplicated
        v.onBackground()
        v.onForeground()
        assertEquals(listOf(aid), v.approvals.value.cards.map { it.id })
    }

    @Test fun goingToBackgroundTellsTheServer() = runTest {
        val v = vm()
        v.send("hello")
        v.onBackground()
        val view = sockets.last().sent.filterIsInstance<ClientMessage.View>().last()
        assertFalse(view.visible)
        assertEquals(v.state.value.conversation?.id, view.conversationId)
        v.onForeground()
        assertTrue(sockets.last().sent.filterIsInstance<ClientMessage.View>().last().visible)
    }

    private fun texts() = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>()

    @Test fun everyTurnGoesThroughAChatClientConnectionAndNamesItsConversation() = runTest {
        val v = vm()
        assertTrue(v.send("first question"))
        // the socket breaks: the next turn opens a new connection
        sockets.last().close()
        assertTrue(v.send("second question"))

        assertEquals(2, hellos.size)
        assertTrue(hellos.all { it.client == "chat" }, "client=chat on every hello: $hellos")
        val t = texts()
        assertEquals(listOf("first question", "second question"), t.map { it.text })
        val cid = v.state.value.conversation?.id
        assertTrue(cid != null && t.all { it.conversationId == cid }, "conversation_id on every turn")
    }

    @Test fun newChatInAProjectCreatesTheConversationThereAtTheFirstMessage() = runTest {
        val v = vm()
        v.newChat("p1")
        assertTrue(history.created.isEmpty(), "nothing is created before the first message")
        v.send("plan the garden")
        assertEquals("p1", history.created.single().projectId)
        assertEquals("p1", v.state.value.conversation?.projectId)
    }

    @Test fun aDraftFromAnotherAppOpensANewChatWithoutSendingIt() = runTest {
        val v = vm()
        v.newChatWithDraft("About my note «Plan»:\n\nPlan\nsteps\n\n")
        assertEquals("About my note «Plan»:\n\nPlan\nsteps\n\n", v.draft.value)
        assertNull(v.state.value.conversation)
        assertTrue(history.created.isEmpty(), "a draft is never sent for the user")
        v.draftConsumed()
        assertNull(v.draft.value)
    }

    @Test fun thePickedAgentIsBoundWhenTheChatIsCreatedButNotCarriedToTheNextOne() = runTest {
        val v = vm()
        v.selectAgent("agent-1")
        assertEquals("agent-1", v.state.value.agentId)
        v.send("what should I sow in March?")
        assertEquals("agent-1", history.created.single().agentId)
        assertEquals("agent-1", v.state.value.conversation?.agentId)
        // once the chat exists, picking another one in the top-bar selector patches it
        v.selectAgent(null)
        assertEquals(io.github.enricof64.eri.shared.history.AgentTarget.None, history.patches.last().second.agent)
        assertNull(v.state.value.agentId)
        v.selectAgent("agent-2")
        assertEquals(io.github.enricof64.eri.shared.history.AgentTarget.Use("agent-2"), history.patches.last().second.agent)
        assertEquals("agent-2", v.state.value.agentId)
        // «Nuova chat» after an agent chat: plain ERI, the pick is not carried over
        v.newChat()
        assertNull(v.state.value.agentId)
        v.send("plain question")
        assertNull(history.created.last().agentId)
    }

    @Test fun aNewChatAlwaysStartsWithEriAndOnlyTheGalleryPicksAnAgent() = runTest {
        history.conversations["chef-chat"] = conv("chef-chat").copy(agentId = "agent-1")
        val v = vm()
        // gallery tap: a new chat, then that agent
        v.newChat()
        v.selectAgent("agent-1")
        assertEquals("agent-1", v.state.value.agentId)
        // «Nuova chat» (button, menu, after a delete…) before sending: back to ERI
        v.newChat()
        assertNull(v.state.value.agentId)
        // reopening the agent's conversation keeps its agent…
        v.open("chef-chat")
        assertEquals("agent-1", v.state.value.agentId)
        // …and a new chat from there is ERI again, also with a draft
        v.newChatWithDraft("hello")
        assertNull(v.state.value.agentId)
        v.send("hello")
        assertNull(history.created.last().agentId)
        // a project's default agent still applies to its new chats
        v.newChat("p1", projectAgentId = "planner")
        assertEquals("planner", v.state.value.agentId)
        v.newChat()
        assertNull(v.state.value.agentId)
    }

    @Test fun aProjectDefaultAgentStartsItsNewChatsAndPlainIsSentAsNone() = runTest {
        val v = vm()
        v.newChat("p1", projectAgentId = "planner")
        assertEquals("planner", v.state.value.agentId)
        v.send("weekend in Lisbon")
        assertEquals("planner", history.created.last().agentId)
        // picking the plain assistant explicitly: "none", or the server would apply the default
        v.newChat("p1", projectAgentId = "planner")
        v.selectAgent(null)
        assertNull(v.state.value.agentId)
        v.send("just a question")
        assertEquals("none", history.created.last().agentId)
        // a project without a default agent: nothing special
        v.newChat("p2", projectAgentId = null)
        v.selectAgent(null)
        v.send("hello")
        assertNull(history.created.last().agentId)
    }

    @Test fun aQuestionCardIsAnsweredWithTheNextTurnAlsoAfterARestart() = runTest {
        val ask = io.github.enricof64.eri.shared.history.AskRequest("ask_1", listOf(
            io.github.enricof64.eri.shared.history.AskQuestion("Size", "Which size?", listOf(
                io.github.enricof64.eri.shared.history.AskOption("S"), io.github.enricof64.eri.shared.history.AskOption("L")), allowOther = false),
            io.github.enricof64.eri.shared.history.AskQuestion("Extras", "Anything else?", emptyList(), allowOther = true, multi = true),
        ))
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("u1", "user", "a shirt please", seq = 1),
            msg("a1", "assistant", "Two questions", "u1", seq = 2).copy(ask = ask))
        nextSocket = { FakeSocket().apply { autoAnswer = false } }
        val v = vm()   // a fresh view model: the card comes from the archive
        v.open("c1")
        val card = v.state.value.messages.last()
        assertEquals("ask_1", card.ask?.id)
        assertTrue(io.github.enricof64.eri.chat.conversation.AskCards.answerable(v.state.value, card))
        var d = io.github.enricof64.eri.chat.conversation.AskDraft()
        d = io.github.enricof64.eri.chat.conversation.AskCards.toggle(ask, d, 0, "L")
        d = io.github.enricof64.eri.chat.conversation.AskCards.setOther(d, 1, " gift wrap ")
        assertTrue(v.answerAsk(ask, d))
        val t = texts().single()
        assertEquals("Size: L\nExtras: gift wrap", t.text)
        assertEquals("ask_1", t.askAnswer?.askId)
        assertEquals(listOf("L"), t.askAnswer?.answers?.first()?.selected)
        // the card is no longer the last message: read-only, a second answer is refused
        assertFalse(io.github.enricof64.eri.chat.conversation.AskCards.answerable(v.state.value, card))
        assertFalse(v.answerAsk(ask, d))
    }

    @Test fun doneCarriesTheAskOfALiveTurn() {
        val ask = io.github.enricof64.eri.shared.history.AskRequest("ask_9", listOf(io.github.enricof64.eri.shared.history.AskQuestion("Pace", "Which pace?")))
        val st = io.github.enricof64.eri.chat.conversation.ConversationReducer.userTurn(
            io.github.enricof64.eri.chat.conversation.ConversationState(), "t1", "plan it")
        val after = io.github.enricof64.eri.chat.conversation.ConversationReducer.onServer(st, ServerMessage.Done("t1", ask = ask))
        assertEquals("ask_9", after.messages.last().ask?.id)
        assertFalse(after.busy)
    }

    @Test fun importedConversationsCanBeContinued() = runTest {
        history.conversations["imp"] = conv("imp", channel = "openwebui", category = "imported")
        val v = vm()
        v.open("imp")
        assertTrue(v.state.value.canSend)
    }

    @Test fun streamsThenReloadsTheStoredBranch() = runTest {
        val v = vm()
        val socket = FakeSocket().apply { autoAnswer = false }
        nextSocket = { socket }
        v.send("hi")
        val turn = texts().single().turnId
        socket.emit(ServerMessage.TextDelta(turn, "Hel"))
        socket.emit(ServerMessage.TextDelta(turn, "lo"))
        val streaming = v.state.value.messages.last()
        assertEquals("Hello", streaming.text)
        assertTrue(streaming.streaming)
        assertTrue(v.state.value.busy)

        val cid = v.state.value.conversation!!.id
        history.pages[cid] = listOf(msg("u1", "user", "hi", seq = 1), msg("a1", "assistant", "Hello", "u1", seq = 2))
        socket.emit(ServerMessage.Done(turn, conversationId = cid, messageId = "a1"))
        val s = v.state.value
        assertFalse(s.busy)
        assertEquals(listOf("u1", "a1"), s.messages.map { it.id }, "local bubbles replaced by the archive")
    }

    @Test fun reasoningToggleSendsTheConfiguredModelOnly() = runTest {
        val v = vm()
        v.send("quick")
        v.setReasoning(true)
        v.send("think hard")
        assertEquals(listOf(null, "model-deep"), texts().map { it.model })

        val noToggle = vm(reasoningModel = null)
        noToggle.setReasoning(true)
        assertFalse(noToggle.reasoning.value)
    }

    @Test fun aFinishedSecretCardMakesATurnWithNoTextOfItsOwn() = runTest {
        // brain-assist SPEC §838: the card's id is all that leaves; the server writes the note. The bubble only says «done».
        val socket = FakeSocket().apply { autoAnswer = false }      // the turn stays in flight: the stored page would replace the local bubble
        nextSocket = { socket }
        val v = vm()
        val id = "sc_" + "a".repeat(32)
        assertTrue(v.sendSecretCardFollowUp(id, "Done in the card."))
        val t = texts().single()
        assertEquals("", t.text)
        assertEquals(id, t.secretCardId)
        assertEquals("Done in the card.", v.state.value.messages.last { it.role == Role.USER }.text)
    }

    @Test fun deepSearchIsSentForTheNextMessageOnlyAndShownOnIt() = runTest {
        val v = vm()
        assertFalse(v.deepSearch.value, "off by default")
        v.setDeepSearch(true)
        v.send("costi reali del fotovoltaico")
        assertFalse(v.deepSearch.value, "one-shot: off once the message is sent")
        v.send("riassumi il punto 2")
        assertEquals(listOf("deep_research", null), texts().map { it.mode })
    }

    @Test fun deepSearchTurnsOffWhenAnotherChatIsOpened() = runTest {
        history.conversations["c1"] = conv("c1")
        val v = vm()
        v.setDeepSearch(true)
        v.open("c1")
        assertFalse(v.deepSearch.value)
        v.setDeepSearch(true)
        v.newChat()
        assertFalse(v.deepSearch.value)
    }

    @Test fun reasoningAppliesToCustomAgentsToo() = runTest {
        val v = vm()
        v.selectAgent("agent-1")
        v.setReasoning(true)
        v.send("plan the week")
        val t = texts().single()
        assertEquals("model-deep", t.model, "the toggle is not tied to the plain assistant")
        assertEquals("agent-1", history.created.single().agentId)
    }

    @Test fun reasoningIsRememberedPerConversationAndOffForANewChat() = runTest {
        history.conversations["c1"] = conv("c1")
        history.conversations["c2"] = conv("c2")
        val v = vm()
        v.open("c1")
        assertFalse(v.reasoning.value, "default off")
        v.setReasoning(true)
        v.open("c2")
        assertFalse(v.reasoning.value, "the choice belongs to c1 only")
        v.open("c1")
        assertTrue(v.reasoning.value, "c1 remembers its toggle")
        v.newChat()
        assertFalse(v.reasoning.value, "a new chat starts off")
        // chosen before the first message: it moves to the conversation just created
        v.setReasoning(true)
        v.send("think about the garden")
        val created = v.state.value.conversation!!.id
        assertEquals(true, reasoningStore.get(created))
        v.open("c2")
        v.open(created)
        assertTrue(v.reasoning.value)
    }

    @Test fun foldersLinkedToANewChatAreSentWhenItIsCreatedThenPatched() = runTest {
        val v = vm()
        v.newChat("p1")
        val nc = io.github.enricof64.eri.shared.history.KnowledgeFolder(path = "/Work/Client Alpha")
        v.setFolders(listOf(nc))
        assertEquals(listOf(nc), v.state.value.newChatFolders)
        assertTrue(history.created.isEmpty(), "nothing is created before the first message")
        v.send("what is in the folder?")
        assertEquals(listOf(nc), history.created.single().knowledgeFolders)
        val cid = v.state.value.conversation!!.id
        assertEquals(listOf(nc), v.state.value.conversation!!.knowledgeFolders)
        assertTrue(v.state.value.newChatFolders.isEmpty())
        // an existing chat: PATCH knowledge_folders
        val srv = io.github.enricof64.eri.shared.history.KnowledgeFolder("local", "/code/demo")
        v.setFolders(listOf(nc, srv))
        assertEquals(cid to listOf(nc, srv), history.patches.last().let { it.first to it.second.knowledgeFolders })
        assertEquals(listOf(nc, srv), v.state.value.conversation!!.knowledgeFolders)
        // a new chat starts with none
        v.newChat()
        assertTrue(v.state.value.newChatFolders.isEmpty())
    }

    @Test fun aChatOfTheOldReasonVariantOpensAsTheAssistantWithTheToggleOn() = runTest {
        // saved by the old «ERI · Reason» selector entry: last turn on the reasoning model, no agent
        history.conversations["old"] = conv("old").copy(model = "model-deep")
        history.conversations["agent"] = conv("agent").copy(model = "model-deep", agentId = "agent-1")
        history.conversations["fast"] = conv("fast").copy(model = "model-fast")
        val v = vm()
        v.open("old")
        assertTrue(v.reasoning.value)
        assertNull(v.state.value.agentId, "it opens as the assistant")
        v.open("agent")
        assertFalse(v.reasoning.value, "an agent whose own model reasons is not the old variant")
        v.open("fast")
        assertFalse(v.reasoning.value)
        // a choice made on this device wins over the inference
        reasoningStore.set("old", false)
        v.open("fast")
        v.open("old")
        assertFalse(v.reasoning.value)
    }

    @Test fun editingAQuestionSendsItsParentSoTheServerBranches() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(
            msg("u1", "user", "first", seq = 1), msg("a1", "assistant", "one", "u1", seq = 2),
            msg("u2", "user", "second", "a1", seq = 3), msg("a2", "assistant", "two", "u2", seq = 4),
        )
        val socket = FakeSocket().apply { autoAnswer = false }
        nextSocket = { socket }
        val v = vm()
        v.open("c1")
        v.startEdit(v.state.value.messages.first { it.id == "u2" })
        v.send("second, rephrased")
        val edit = texts().single()
        assertEquals("a1", edit.parentId)
        // the edited question and what followed are no longer shown while the new branch streams
        assertTrue(v.state.value.messages.none { it.id == "u2" || it.id == "a2" })
        socket.emit(ServerMessage.Done(edit.turnId, conversationId = "c1"))

        // editing the very first question starts a new root
        history.pages["c1"] = listOf(msg("u1", "user", "first", seq = 1), msg("a1", "assistant", "one", "u1", seq = 2))
        v.reload()
        v.startEdit(v.state.value.messages.first { it.id == "u1" })
        v.send("first, again")
        assertEquals("root", texts().last().parentId)
    }

    @Test fun attachmentsGoBeforeTheTextOfTheSameTurn() = runTest {
        nextSocket = { FakeSocket().apply { autoAnswer = false } }
        val v = vm()
        v.addAttachments(listOf(
            PendingAttachment("a", "content://x/1", "photo.jpg", "image/jpeg", 10),
            PendingAttachment("b", "content://x/2", "big.pdf", "application/pdf", 1_600_000),
        ))
        v.send("what is this?")
        val sent = sockets.single().sent.drop(1) // after hello
        val text = sent.indexOfFirst { it is ClientMessage.Text }
        val turn = (sent[text] as ClientMessage.Text).turnId
        assertTrue(sent.take(text).isNotEmpty())
        assertTrue(sent.take(text).all {
            when (it) {
                is ClientMessage.File -> it.turnId == turn
                is ClientMessage.FileStart -> it.turnId == turn
                is ClientMessage.FileChunk -> it.turnId == turn
                is ClientMessage.FileEnd -> it.turnId == turn
                else -> false
            }
        })
        assertEquals(1, sent.count { it is ClientMessage.File }, "small file in one message")
        assertEquals(1, sent.count { it is ClientMessage.FileStart }, "big file in chunks")
        assertTrue(v.attachments.value.isEmpty())
        assertEquals(listOf("photo.jpg", "big.pdf"), v.state.value.messages.first { it.role == Role.USER }.attachments.map { it.name })
    }

    @Test fun aPickedFileSpinsUntilItsReadIsDone() = runTest {
        readGate = kotlinx.coroutines.CompletableDeferred()
        val v = vm()
        v.addAttachments(listOf(PendingAttachment("a", "content://x/1", "a.pdf", "application/pdf", 10)))
        assertEquals(AttachmentLoad.READING, v.attachmentLoads.value["a"])
        assertFalse(v.attachmentLoads.value.allReady(v.attachments.value), "send waits")
        readGate!!.complete(Unit)
        assertEquals(AttachmentLoad.READY, v.attachmentLoads.value["a"])
        assertTrue(v.attachmentLoads.value.allReady(v.attachments.value))
    }

    @Test fun anUnreadableFileFailsItsChipTellsTheHostAndBlocksSend() = runTest {
        unreadable += "bad.pdf"
        val v = vm()
        val told = mutableListOf<String>()
        v.onAttachmentReadFailed = { told += it.id }
        v.addAttachments(listOf(PendingAttachment("a", "content://x/1", "bad.pdf", "application/pdf", 10)))
        assertEquals(AttachmentLoad.FAILED, v.attachmentLoads.value["a"])
        assertEquals(listOf("a"), told)
        assertFalse(v.attachmentLoads.value.allReady(v.attachments.value))
        v.removeAttachment("a")
        assertTrue(v.attachmentLoads.value.isEmpty(), "the removed chip leaves no state")
        assertTrue(v.attachmentLoads.value.allReady(v.attachments.value))
    }

    @Test fun theBytesReadWhenPickedAreNotReadAgainAtSend() = runTest {
        nextSocket = { FakeSocket().apply { autoAnswer = false } }
        val v = vm()
        v.addAttachments(listOf(PendingAttachment("a", "content://x/1", "a.pdf", "application/pdf", 10)))
        assertEquals(listOf("a"), reads)
        v.send("read it")
        assertEquals(listOf("a"), reads, "one read, at the pick")
        assertEquals(1, sockets.single().sent.count { it is ClientMessage.File })
        assertTrue(v.attachmentLoads.value.isEmpty())
    }

    @Test fun pagesOlderMessagesWithTheSeqCursor() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = (1..100).map { i -> msg("m$i", if (i % 2 == 1) "user" else "assistant", "text $i", seq = i) }
        val v = vm()
        v.open("c1")
        assertEquals(40, v.state.value.messages.size)
        assertTrue(v.state.value.hasMore)
        v.loadOlder()
        assertEquals(listOf<Int?>(61), history.olderRequests)
        assertEquals(80, v.state.value.messages.size)
        assertEquals("m21", v.state.value.messages.first().id)
        v.loadOlder()
        assertEquals(100, v.state.value.messages.size)
        assertFalse(v.state.value.hasMore)
    }

    @Test fun branchSwitchAndRegenerateUseTheHistoryApi() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(
            msg("u1", "user", "q", seq = 1),
            msg("a2", "assistant", "second answer", "u1", seq = 3, siblings = MessageSiblings(listOf("a1", "a2"), 1)),
        )
        val v = vm()
        v.open("c1")
        val answer = v.state.value.messages.last()
        assertEquals("2/2", answer.siblings?.label)
        v.switchBranch(answer.siblings!!.previous!!)
        assertEquals("c1" to "a1", history.branchSwitches.single())

        v.setReasoning(true)
        v.regenerate(v.state.value.messages.last())
        assertEquals("c1" to "model-deep", history.regenerations.single())
        assertFalse(v.state.value.busy)
    }

    @Test fun offlineShowsTheCachedCopyReadOnly() = runTest {
        cache.savePage(ConversationPage(conv("c1"), listOf(msg("u1", "user", "cached question"))))
        history.offline = true
        val v = vm()
        v.open("c1")
        val s = v.state.value
        assertTrue(s.offlineCopy)
        assertEquals("cached question", s.messages.single().text)
        assertFalse(s.canSend)
        assertFalse(v.send("can I write?"))
    }

    @Test fun otherCategoriesAreReadOnlyAndAssistantOnesCanBePromoted() = runTest {
        history.conversations["wa"] = conv("wa", channel = "whatsapp")
        history.conversations["as"] = conv("as", channel = "assist")
        history.pages["as"] = listOf(msg("u1", "user", "timer?"), msg("a1", "assistant", "done", "u1"))
        val v = vm()
        v.open("wa")
        assertFalse(v.state.value.canSend)
        assertFalse(v.state.value.canPromote)
        v.open("as")
        assertFalse(v.state.value.canSend)
        assertTrue(v.state.value.canPromote)
        v.promote("u1")
        assertEquals("c-promoted", v.state.value.conversation?.id)
    }

    @Test fun aDeepLinkToTheOpenConversationReloadsTurnsAddedElsewhere() = runTest {
        history.conversations["as"] = conv("as", channel = "assist")
        history.pages["as"] = listOf(msg("u1", "user", "timer?", seq = 1), msg("a1", "assistant", "done", "u1", seq = 2))
        val v = vm()
        v.open("as")
        assertEquals(2, v.state.value.messages.size)
        // the side-key Assist answered two more questions in the same conversation
        history.pages["as"] = history.pages["as"]!! +
            listOf(msg("u2", "user", "and the weather?", "a1", seq = 3), msg("a2", "assistant", "sunny", "u2", seq = 4))
        v.open("as")                       // a list tap on the open conversation: nothing to do
        assertEquals(2, v.state.value.messages.size)
        v.open("as", refresh = true)       // "continue in the chat app" deep link
        assertEquals(listOf("u1", "a1", "u2", "a2"), v.state.value.messages.map { it.id })
    }

    @Test fun stopCancelsTheTurnInFlight() = runTest {
        val socket = FakeSocket().apply { autoAnswer = false }
        nextSocket = { socket }
        val v = vm()
        v.send("long answer please")
        assertTrue(v.state.value.busy)
        v.stop()
        assertTrue(socket.sent.any { it is ClientMessage.Cancel })
        assertFalse(v.state.value.busy)
        assertNull(v.state.value.turnId)
    }

    // ── turns that outlive the socket (SPEC §16.8) ──────────────────────────

    @Test fun aSocketClosedMidTurnIsNotAnErrorTheAppReattachesAndKeepsStreaming() = runTest {
        val first = FakeSocket().apply { autoAnswer = false }
        nextSocket = { first }
        val v = vm()
        v.send("write a long story")
        val turn = texts().single().turnId
        val cid = v.state.value.conversation!!.id
        first.emit(ServerMessage.TextDelta(turn, "Once upon"))

        // the next socket answers `attach` with the text written meanwhile
        val second = FakeSocket().apply {
            autoAnswer = false
            onAttach = { a -> emit(ServerMessage.TurnState(a.conversationId, "streaming", turn, "Once upon a time", "")) }
        }
        nextSocket = { second }
        first.close()

        val attach = second.sent.filterIsInstance<ClientMessage.Attach>().single()
        assertEquals(cid, attach.conversationId)
        var s = v.state.value
        assertTrue(s.busy && !s.reattaching)
        assertEquals(turn, s.turnId)
        assertEquals("Once upon a time", s.messages.last().text)
        assertFalse(s.messages.last().isError)

        second.emit(ServerMessage.TextDelta(turn, ", the end."))
        assertEquals("Once upon a time, the end.", v.state.value.messages.last().text)
        history.pages[cid] = listOf(msg("u1", "user", "write a long story", seq = 1),
            msg("a1", "assistant", "Once upon a time, the end.", "u1", seq = 2))
        second.emit(ServerMessage.Done(turn, conversationId = cid, messageId = "a1"))
        s = v.state.value
        assertFalse(s.busy)
        assertEquals(listOf("u1", "a1"), s.messages.map { it.id })
    }

    @Test fun aTurnThatFinishedWhileAwayReloadsTheStoredAnswer() = runTest {
        val first = FakeSocket().apply { autoAnswer = false }
        nextSocket = { first }
        val v = vm()
        v.send("question")
        val cid = v.state.value.conversation!!.id
        history.pages[cid] = listOf(msg("u1", "user", "question", seq = 1), msg("a1", "assistant", "answer", "u1", seq = 2))
        nextSocket = { FakeSocket().apply { autoAnswer = false; onAttach = { a -> emit(ServerMessage.TurnState(a.conversationId, "done")) } } }
        first.close()
        val s = v.state.value
        assertFalse(s.busy || s.reattaching)
        assertEquals("answer", s.messages.last().text)
    }

    @Test fun openingAConversationWithARunningTurnShowsItAndAttaches() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("u0", "user", "earlier", seq = 1), msg("a0", "assistant", "reply", "u0", seq = 2))
        history.turnStates["c1"] = TurnStatus("c1", TurnStatus.STREAMING, "t9", "Half an ans", userText = "a new question")
        val socket = FakeSocket().apply {
            autoAnswer = false
            onAttach = { a -> emit(ServerMessage.TurnState(a.conversationId, "streaming", "t9", "Half an answer", "")) }
        }
        nextSocket = { socket }
        val v = vm()
        v.open("c1")
        assertEquals("c1", socket.sent.filterIsInstance<ClientMessage.Attach>().single().conversationId)
        val s = v.state.value
        assertTrue(s.busy)
        assertEquals("t9", s.turnId)
        assertEquals(listOf("earlier", "reply", "a new question", "Half an answer"), s.messages.map { it.text })

        // Stop works on the re-attached turn
        v.stop()
        assertTrue(socket.sent.any { it is ClientMessage.Cancel && it.turnId == "t9" })
        assertFalse(v.state.value.busy)
    }

    // ── lost connections while away (field report: red error after switching app) ──

    private val down: () -> FakeSocket = { throw BrainApiException(0, "network", "unreachable") }

    /** A turn in flight on a socket that never answers by itself. */
    private fun startSilentTurn(v: ConversationViewModel): Pair<FakeSocket, String> {
        val first = FakeSocket().apply { autoAnswer = false }
        nextSocket = { first }
        v.send("find me a film for tonight")
        return first to texts().single().turnId
    }

    private fun storeAnswer(cid: String, turn: String) {
        history.pages[cid] = listOf(msg("u1", "user", "find me a film for tonight", seq = 1),
            msg("a1", "assistant", "Try a classic comedy.", "u1", seq = 2))
        history.turnStates[cid] = TurnStatus(cid, "done", turn)
    }

    private fun attachAnswersDone() = FakeSocket().apply {
        autoAnswer = false
        onAttach = { a -> emit(ServerMessage.TurnState(a.conversationId, "done")) }
    }

    @Test fun aSocketClosedInTheBackgroundWaitsAndTheAnswerAppearsOnReturn() = runTest {
        val v = vm()
        val (first, turn) = startSilentTurn(v)
        val cid = v.state.value.conversation!!.id
        v.onBackground()
        nextSocket = down                        // in the background the network may be cut off
        first.close()
        advanceUntilIdle()
        var s = v.state.value
        assertTrue(s.reattaching && s.busy, "waiting, not failed: $s")
        assertEquals(1, sockets.size, "no reconnect while in the background (the server notifies instead)")
        assertFalse(s.messages.last().isError)

        storeAnswer(cid, turn)
        nextSocket = ::attachAnswersDone
        v.onForeground()
        advanceUntilIdle()
        s = v.state.value
        assertFalse(s.busy || s.reattaching)
        assertNull(s.lostTurnId)
        assertEquals("Try a classic comedy.", s.messages.last().text)
        assertTrue(s.messages.none { it.isError || it.connectionLost })
    }

    @Test fun onlyRepeatedFailuresOnScreenShowTheErrorAndRetryReattachesWithoutResending() = runTest {
        val v = vm()
        val (first, turn) = startSilentTurn(v)
        nextSocket = down
        history.offline = true                   // REST down too
        first.close()
        advanceUntilIdle()
        var s = v.state.value
        assertEquals(turn, s.lostTurnId)
        assertFalse(s.busy || s.reattaching)
        assertTrue(s.messages.last().connectionLost && s.messages.last().isError)
        assertEquals(1, sockets.size)

        // «Retry»: reconnects and attaches; the question is NOT sent again
        history.offline = false
        val resumed = FakeSocket().apply {
            autoAnswer = false
            onAttach = { a -> emit(ServerMessage.TurnState(a.conversationId, "streaming", turn, "Try a", "")) }
        }
        nextSocket = { resumed }
        v.retryConnection()
        advanceUntilIdle()
        s = v.state.value
        assertTrue(s.busy && !s.reattaching)
        assertEquals("Try a", s.messages.last().text)
        assertFalse(s.messages.last().isError || s.messages.last().connectionLost)
        assertEquals(1, texts().size, "retry must never resend the question")
        assertEquals(1, resumed.sent.filterIsInstance<ClientMessage.Attach>().size)
    }

    @Test fun backOnScreenAfterALostConnectionTheFinishedAnswerReplacesTheError() = runTest {
        val v = vm()
        val (first, turn) = startSilentTurn(v)
        val cid = v.state.value.conversation!!.id
        nextSocket = down
        history.offline = true
        first.close()
        advanceUntilIdle()
        assertEquals(turn, v.state.value.lostTurnId)

        // the server finished meanwhile; the app comes back to the foreground
        history.offline = false
        storeAnswer(cid, turn)
        nextSocket = ::attachAnswersDone
        v.onBackground()
        v.onForeground()
        advanceUntilIdle()
        val s = v.state.value
        assertNull(s.lostTurnId)
        assertFalse(s.busy)
        assertEquals(listOf("u1", "a1"), s.messages.map { it.id })
        assertTrue(s.messages.none { it.isError })
    }

    @Test fun whenTheSocketCannotOpenTheRestTurnStateStillShowsTheFinishedAnswer() = runTest {
        val v = vm()
        val (first, turn) = startSilentTurn(v)
        val cid = v.state.value.conversation!!.id
        storeAnswer(cid, turn)
        nextSocket = down
        first.close()
        advanceUntilIdle()
        val s = v.state.value
        assertFalse(s.busy || s.reattaching)
        assertNull(s.lostTurnId)
        assertEquals("Try a classic comedy.", s.messages.last().text)
    }

    @Test fun theNotificationTapOnALostTurnShowsTheFinalAnswer() = runTest {
        val v = vm()
        val (first, turn) = startSilentTurn(v)
        val cid = v.state.value.conversation!!.id
        nextSocket = down
        history.offline = true
        first.close()
        advanceUntilIdle()
        assertEquals(turn, v.state.value.lostTurnId)

        history.offline = false
        storeAnswer(cid, turn)
        v.open(cid, refresh = true)              // «ERI replied» notification
        advanceUntilIdle()
        val s = v.state.value
        assertNull(s.lostTurnId)
        assertEquals("Try a classic comedy.", s.messages.last().text)
        assertTrue(s.messages.none { it.isError })
    }

    @Test fun offlineTheTurnWaitsAndReattachesWhenTheNetworkComesBack() = runTest {
        val v = vm()
        val (first, turn) = startSilentTurn(v)
        val cid = v.state.value.conversation!!.id
        v.onConnectivity(false)
        nextSocket = down
        first.close()
        advanceUntilIdle()
        assertTrue(v.state.value.reattaching)
        assertNull(v.state.value.lostTurnId)
        assertEquals(1, sockets.size)

        storeAnswer(cid, turn)
        nextSocket = ::attachAnswersDone
        v.onConnectivity(true)
        advanceUntilIdle()
        val s = v.state.value
        assertFalse(s.busy || s.reattaching)
        assertEquals("Try a classic comedy.", s.messages.last().text)
    }

    @Test fun aSocketThatDiedSilentlyWhileAwayIsCheckedOnReturn() = runTest {
        val v = vm()
        val (_, turn) = startSilentTurn(v)        // the socket object stays "open" but nothing arrives
        val cid = v.state.value.conversation!!.id
        v.onBackground()
        storeAnswer(cid, turn)
        v.onForeground()
        advanceUntilIdle()
        val s = v.state.value
        assertFalse(s.busy)
        assertEquals("Try a classic comedy.", s.messages.last().text)
    }

    @Test fun aStaleTurnStateOfAnEarlierTurnDoesNotEndTheCurrentOne() = runTest {
        val v = vm()
        val (_, turn) = startSilentTurn(v)
        val cid = v.state.value.conversation!!.id
        history.turnStates[cid] = TurnStatus(cid, "done", "an-earlier-turn")
        v.onBackground()
        v.onForeground()
        advanceUntilIdle()
        val s = v.state.value
        assertTrue(s.busy)
        assertEquals(turn, s.turnId)
    }

    // ── SPEC §37.3: the server's defaults for new chats ─────────────────────

    @Test fun serverPrefsReasoningDefaultAppliedOnNewChat() = runTest {
        history.prefs = io.github.enricof64.eri.shared.history.ChatPrefs(showThinking = true, reasoningDefault = true, reasoningLevel = "high")
        val v = vm()
        v.newChat()
        advanceUntilIdle()
        assertTrue(v.reasoning.value)
        assertEquals("high", v.reasoningLevel.value)
    }

    @Test fun aToggleTouchedInTheNewChatIsKeptUntilTheNextNewChat() = runTest {
        history.prefs = io.github.enricof64.eri.shared.history.ChatPrefs(showThinking = true, reasoningDefault = true)
        val v = vm()
        v.newChat()
        advanceUntilIdle()
        v.setReasoning(false)
        v.loadChatPrefs()
        advanceUntilIdle()
        assertFalse(v.reasoning.value)
        v.newChat()
        advanceUntilIdle()
        assertTrue(v.reasoning.value)
    }

    @Test fun deviceLevelsAreMigratedOnceToTheServer() = runTest {
        val store = MemoryReasoningStore()
        store.setLevel("c1", "low"); store.setLevel("c2", "high"); store.setLevel("c3", "high")
        reasoningStore = store
        history.prefs = io.github.enricof64.eri.shared.history.ChatPrefs(showThinking = true, reasoningDefault = false)
        val v = vm()
        v.newChat()
        advanceUntilIdle()
        assertEquals("high", history.prefs?.reasoningLevel)
        assertTrue(store.levelMigrated())
        val puts = history.prefsPuts.size
        v.newChat()
        advanceUntilIdle()
        assertEquals(puts, history.prefsPuts.size)
    }

    @Test fun anOlderServerGetsNoMigration() = runTest {
        val store = MemoryReasoningStore()
        store.setLevel("c1", "high")
        reasoningStore = store
        history.prefs = io.github.enricof64.eri.shared.history.ChatPrefs(showThinking = true)
        val v = vm()
        v.newChat()
        advanceUntilIdle()
        assertTrue(history.prefsPuts.isEmpty())
        assertFalse(store.levelMigrated())
        assertFalse(v.reasoning.value)
    }
}
