// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatModelSource
import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ModelChoiceState
import io.github.enricof64.eri.chat.conversation.ThinkingUi
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.ModelCost
import io.github.enricof64.eri.shared.history.PaidAmount
import io.github.enricof64.eri.shared.history.PaidUsage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.PaidTurn
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.Timings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.
private val LOCAL = CodeModelInfo(id = "local-chat", label = "Local chat", paid = false)
private val PAID = CodeModelInfo(id = "openrouter/vendor/model-x", label = "Model X", paid = true,
    cost = ModelCost(3.0, 15.0, "USD"), costNote = "Billed by the provider")
private val OFF = CodeModelInfo(id = "local-off", available = false, reason = "not loaded")

class ChatModelsRulesTest {
    @Test fun anExplicitModelWinsOverTheReasonToggleAndAutomaticKeepsIt() {
        assertEquals("local-chat", ChatModels.effective("local-chat", reasoning = true, reasoningModel = "model-deep"))
        assertEquals("model-deep", ChatModels.effective(null, reasoning = true, reasoningModel = "model-deep"))
        assertNull(ChatModels.effective(null, reasoning = false, reasoningModel = "model-deep"))
        assertNull(ChatModels.effective(null, reasoning = true, reasoningModel = null))
    }

    @Test fun onlyAPaidModelNotYetConfirmedInThisConversationAsks() {
        val all = listOf(LOCAL, PAID)
        assertNull(ChatModels.needsConfirmation(all, null, emptySet(), "c1"))
        assertNull(ChatModels.needsConfirmation(all, LOCAL.id, emptySet(), "c1"))
        assertEquals(PAID, ChatModels.needsConfirmation(all, PAID.id, emptySet(), "c1"))
        assertNull(ChatModels.needsConfirmation(all, PAID.id, setOf("c1"), "c1"))
        assertEquals(PAID, ChatModels.needsConfirmation(all, PAID.id, setOf("c1"), "c2"))
        assertEquals(ChatModels.NEW_CHAT, ChatModels.key(null))
    }

    @Test fun aConfirmationInANewChatMovesToTheCreatedConversation() {
        assertEquals(setOf("c9"), ChatModels.adopt(setOf(ChatModels.NEW_CHAT), "c9"))
        assertEquals(setOf("c1"), ChatModels.adopt(setOf("c1"), "c9"))
    }

    @Test fun unavailableOrUnknownPicksFallBackToAutomatic() {
        val all = listOf(LOCAL, PAID, OFF)
        assertEquals(PAID.id, ChatModels.validSelection(all, PAID.id))
        assertNull(ChatModels.validSelection(all, OFF.id))
        assertNull(ChatModels.validSelection(all, "gone"))
        assertNull(ChatModels.validSelection(all, null))
    }

    @Test fun thePaidCostOfATurnIsKeptAcrossTheReloadOfThePage() {
        var s = ConversationReducer.userTurn(ConversationState(), "t1", "hello")
        val paid = PaidTurn(model = PAID.id, input = 1200, output = 300, cost = 0.012, currency = "USD")
        s = ConversationReducer.onServer(s, ServerMessage.Done("t1", messageId = "a1", timings = Timings(paid = paid)))
        assertEquals(paid, s.messages.last().paid)
        val page = ConversationPage(HistoryConversation("c1"), listOf(
            HistoryMessage(id = "u1", seq = 1, role = "user", content = "hello"),
            HistoryMessage(id = "a1", parentId = "u1", seq = 2, role = "assistant", content = "hi"),
        ))
        val reloaded = ConversationReducer.loaded(s, page)
        assertEquals(paid, reloaded.messages.single { it.id == "a1" }.paid)
        assertNull(reloaded.messages.single { it.id == "u1" }.paid)
    }

    @Test fun paidTimingsAreParsedFromTheDoneMessage() {
        val m = io.github.enricof64.eri.shared.model.WsCodec.decodeServer(
            """{"type":"done","turn_id":"t1","timings":{"model":"x","paid":{"model":"openrouter/vendor/model-x","input":10,"output":5,"cost":0.0004,"currency":"USD"}}}""",
        ) as ServerMessage.Done
        assertEquals(0.0004, m.timings?.paid?.cost)
        assertEquals("openrouter/vendor/model-x", m.timings?.paid?.model)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class ChatModelSelectionTest {
    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()
    private var nextSocket: () -> FakeSocket = { FakeSocket() }
    private val usageAsked = mutableListOf<String>()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private val source = object : ChatModelSource {
        override suspend fun chatModels() = listOf(LOCAL, PAID, OFF)
        override suspend fun paidUsage(conversationId: String): PaidUsage {
            usageAsked += conversationId
            return PaidUsage(total = PaidAmount(0.05, "USD"))
        }
    }

    private fun vm(models: ChatModelSource? = source) = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> nextSocket().also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = "model-deep",
        texts = ConversationViewModel.Texts("closed", "no actions", "offline",
            errorText = { code -> if (code == "models.budget_exceeded") "Provider budget used up" else null }),
        describe = { it.message ?: "error" },
        models = models,
    )

    @Test fun aWorkSpaceListIsMarkedSoThePickerCanExplainIt() = runTest {
        val spaced = object : ChatModelSource {
            override suspend fun chatModels() = listOf(LOCAL)
            override suspend fun chatModelList() = io.github.enricof64.eri.shared.history.CodeModelList(listOf(LOCAL), spaceScoped = true)
            override suspend fun paidUsage(conversationId: String) = PaidUsage()
        }
        assertTrue(vm(spaced).modelChoice.value.spaceScoped)
        assertFalse(vm().modelChoice.value.spaceScoped, "the personal list is not marked")
        val parsed = io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(
            io.github.enricof64.eri.shared.history.CodeModelList.serializer(), """{"results":[],"space_scoped":true}""")
        assertTrue(parsed.spaceScoped)
    }

    @Test fun pinningFromThePickerIsShownAtOnceSavedAndPutBackWhenTheServerRefuses() = runTest {
        val a = CodeModelInfo(id = "a", label = "A", paid = true, cloud = true)
        val b = CodeModelInfo(id = "b", label = "B", paid = true, cloud = true)
        val saved = mutableListOf<List<String>>()
        var fail = false
        val src = object : ChatModelSource {
            override suspend fun chatModels() = listOf(LOCAL, a, b)
            override suspend fun paidUsage(conversationId: String) = PaidUsage()
            override suspend fun pinnedModels(): List<String>? = listOf("a")
            override suspend fun setPinnedModels(ids: List<String>): List<String>? {
                if (fail) throw IllegalStateException("offline")
                saved += ids
                return ids
            }
        }
        val v = vm(src)
        assertEquals(listOf("a"), v.modelChoice.value.pins)                // what the server stored for this person
        v.togglePin("b")
        assertEquals(listOf("a", "b"), v.modelChoice.value.pins)
        assertEquals(listOf(listOf("a", "b")), saved)
        fail = true
        v.togglePin("a")
        assertEquals(listOf("a", "b"), v.modelChoice.value.pins, "a refused save puts the pins back")
        assertNull(vm(source).modelChoice.value.pins, "an older server stores none: never customised")
    }

    private fun texts() = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>()

    @Test fun theSelectorListsTheRegistryAndStartsOnAutomatic() = runTest {
        val v = vm()
        assertEquals(listOf(LOCAL.id, PAID.id, OFF.id), v.modelChoice.value.models.map { it.id })
        assertNull(v.modelChoice.value.selected)
        v.selectModel(OFF.id) // unavailable: stays automatic
        assertNull(v.modelChoice.value.selected)
        assertTrue(vm(models = null).modelChoice.value.models.isEmpty(), "no source: no selector")
    }

    @Test fun automaticKeepsTheReasonToggleAndAnExplicitModelOverridesIt() = runTest {
        val v = vm()
        v.setReasoning(true)
        assertTrue(v.send("first"))
        assertEquals("model-deep", texts().last().model)
        v.selectModel(LOCAL.id)
        assertTrue(v.send("second"))
        assertEquals(LOCAL.id, texts().last().model)
        v.selectModel(null)
        v.setReasoning(false)
        assertTrue(v.send("third"))
        assertNull(texts().last().model)
    }

    @Test fun theFirstPaidTurnOfAConversationAsksOnceThenGoes() = runTest {
        val v = vm()
        v.selectModel(PAID.id)
        assertFalse(v.send("hello there"), "nothing is sent before the confirmation")
        assertTrue(texts().isEmpty())
        val c = assertNotNull(v.modelChoice.value.confirm)
        assertEquals(PAID.id, c.model.id)
        assertEquals("hello there", c.text)

        v.confirmPaid()
        assertNull(v.modelChoice.value.confirm)
        assertEquals("hello there", texts().single().text)
        assertEquals(PAID.id, texts().single().model)
        assertEquals("", v.draft.value, "the composer is emptied once the confirmed turn is sent")

        // the same conversation is not asked again
        assertTrue(v.send("and again"))
        assertEquals(2, texts().size)

        // a new chat resets to automatic, and a paid pick asks again there
        v.newChat()
        assertNull(v.modelChoice.value.selected)
        v.selectModel(PAID.id)
        assertFalse(v.send("new chat"))
        assertNotNull(v.modelChoice.value.confirm)
        v.dismissPaid()
        assertNull(v.modelChoice.value.confirm)
        assertEquals(2, texts().size, "dismissed: nothing sent")
    }

    @Test fun aPaidAnswerRefreshesTheConversationTotal() = runTest {
        nextSocket = { FakeSocket().apply { autoAnswer = false } }
        val v = vm()
        v.selectModel(PAID.id)
        v.send("q")
        v.confirmPaid()
        val turn = texts().single()
        sockets.last().emit(ServerMessage.Done(turn.turnId, conversationId = turn.conversationId, messageId = "a1",
            timings = Timings(paid = PaidTurn(PAID.id, 10, 5, 0.001, "USD"))))
        assertEquals(listOf(turn.conversationId), usageAsked)
        assertEquals(0.05, v.modelChoice.value.total?.amount)
    }

    @Test fun aBudgetErrorIsSaidInTheUsersLanguage() = runTest {
        nextSocket = { FakeSocket().apply { autoAnswer = false } }
        val v = vm()
        v.send("q")
        val turn = texts().single()
        sockets.last().emit(ServerMessage.Error(turn.turnId, code = "models.budget_exceeded", message = "budget exceeded for provider"))
        val bubble = v.state.value.messages.last { it.role == Role.ASSISTANT }
        assertTrue(bubble.isError)
        assertEquals("Provider budget used up", bubble.text)
    }

    @Test fun cloudRowsFromYourOwnKey() {
        val own = CodeModelInfo(id = "p1/claude-x", paid = true, cloud = true, vendor = "gemini", key = "own")
        val space = own.copy(id = "p2/claude-x", vendor = "anthropic", key = "space")
        val local = CodeModelInfo(id = "eri-high")
        assertEquals(true, ChatModels.isCloud(own))
        assertEquals(false, ChatModels.isCloud(local))
        assertEquals("Google Gemini", ChatModels.vendorName(own.vendor))
        assertEquals("Mistral", ChatModels.vendorName("mistral"))
        assertEquals(null, ChatModels.vendorName("claude-max"))
        assertEquals(false, ChatModels.isSpaceKey(own))
        assertEquals(true, ChatModels.isSpaceKey(space))
    }

    @Test fun thinkingCapsWhenServerSupportsIt() {
        val auto = ModelThinking(true, listOf("low", "medium", "high"), "high")
        val state = ModelChoiceState(auto = auto)
        assertEquals(auto, ChatModels.caps(state))

        val selected = ModelChoiceState(auto = auto, models = listOf(LOCAL), selected = LOCAL.id)
        assertEquals(ModelThinking(), ChatModels.caps(selected), "model without thinking caps")

        val supported = LOCAL.copy(supportsThinking = true, reasoningLevels = listOf("low", "high"), defaultReasoningLevel = "high")
        val stateSupported = ModelChoiceState(auto = auto, models = listOf(supported), selected = supported.id)
        assertEquals(supported.thinking, ChatModels.caps(stateSupported))
    }

    @Test fun levelReturnsChosenOrDefaultOrFirst() {
        val caps = ModelThinking(true, listOf("low", "medium", "high"), "high")
        assertEquals("low", ChatModels.level(caps, "low"))
        assertEquals("high", ChatModels.level(caps, null), "null: use default")
        assertEquals("high", ChatModels.level(caps, "bogus"), "bogus: use default")
        assertEquals("low", ChatModels.level(caps.copy(defaultReasoningLevel = null), "bogus"), "no default: use first")
        assertNull(ChatModels.level(ModelThinking(), null), "no levels: return null")
    }

    @Test fun turnModelOlderServerVsNewServerWithThinking() {
        // Older server: no auto
        val oldState = ModelChoiceState()
        val oldTm = ChatModels.turnModel(oldState, true, null, "model-deep")
        assertEquals("model-deep", oldTm.model)
        assertNull(oldTm.thinking)

        // Newer server with thinking support
        val newCaps = ModelThinking(true, listOf("low", "medium", "high"), "high")
        val newState = ModelChoiceState(auto = newCaps)
        val newTm = ChatModels.turnModel(newState, true, "low", "model-deep")
        assertNull(newTm.model, "auto: no explicit model")
        assertEquals(true, newTm.thinking)
        assertEquals("low", newTm.reasoningLevel)
    }

    @Test fun thinkingUiShowsWhenModelSupportsIt() {
        // Old server
        val oldState = ModelChoiceState()
        val oldUi = ChatModels.thinkingUi(oldState, true, null, null)
        assertFalse(oldUi.shown, "old server: hidden")

        // New server, auto supports
        val caps = ModelThinking(true, listOf("low", "high"), "high")
        val newState = ModelChoiceState(auto = caps)
        val newUi = ChatModels.thinkingUi(newState, true, null, null)
        assertTrue(newUi.shown)
        assertFalse(newUi.locked)
        assertEquals(listOf("low", "high"), newUi.levels)

        // Selected model without support
        val noThink = LOCAL
        val stateNoThink = ModelChoiceState(auto = caps, models = listOf(noThink), selected = noThink.id)
        val uiNoThink = ChatModels.thinkingUi(stateNoThink, true, null, null)
        assertFalse(uiNoThink.shown)

        // Selected model with support
        val withThink = noThink.copy(supportsThinking = true, reasoningLevels = listOf("medium", "high"), defaultReasoningLevel = "medium")
        val stateWithThink = ModelChoiceState(auto = caps, models = listOf(withThink), selected = withThink.id)
        val uiWithThink = ChatModels.thinkingUi(stateWithThink, false, null, null)
        assertTrue(uiWithThink.shown)
        assertFalse(uiWithThink.locked)
        assertEquals(listOf("medium", "high"), uiWithThink.levels)
    }

    @Test fun capsWhenNothingSelectedUsesDefaultModelsThenAuto() {
        val auto = ModelThinking(true, listOf("low", "high"), "high")
        // No default model: use auto
        val stateNoDefault = ModelChoiceState(auto = auto, selected = null)
        assertEquals(auto, ChatModels.caps(stateNoDefault))

        // With default model: use it
        val defaultM = LOCAL.copy(supportsThinking = true, reasoningLevels = listOf("low", "medium"), defaultReasoningLevel = "medium")
        val stateWithDefault = ModelChoiceState(auto = auto, defaultModel = defaultM, selected = null)
        assertEquals(defaultM.thinking, ChatModels.caps(stateWithDefault))

        // Explicitly selected: ignore default
        val selected = LOCAL.copy(id = "other")
        val stateSelected = ModelChoiceState(auto = auto, models = listOf(selected), defaultModel = defaultM, selected = selected.id)
        assertEquals(selected.thinking, ChatModels.caps(stateSelected))
    }

    @Test fun chipLabelShowsSelectedOrDefaultOrNull() {
        val main = LOCAL.copy(label = "Main 27B")
        val other = PAID.copy(label = "Other")

        // Selected model
        val stateSelected = ModelChoiceState(models = listOf(main, other), selected = other.id)
        assertEquals("Other", ChatModels.chipLabel(stateSelected))

        // Default model when nothing selected
        val stateDefault = ModelChoiceState(models = listOf(main, other), defaultModel = main, selected = null)
        assertEquals("Main 27B", ChatModels.chipLabel(stateDefault))

        // No selection, no default
        val stateNone = ModelChoiceState(models = listOf(main, other), selected = null)
        assertNull(ChatModels.chipLabel(stateNone))
    }

    @Test fun alwaysOnModelHidesToggleButKeepsLevel() = runTest {
        val alwaysOn = LOCAL.copy(
            supportsThinking = true,
            reasoningLevels = listOf("low", "medium", "high"),
            defaultReasoningLevel = "medium",
            thinkingToggle = false
        )
        val state = ModelChoiceState(models = listOf(alwaysOn), selected = alwaysOn.id)

        // thinkingUi should show alwaysOn=true
        val ui = ChatModels.thinkingUi(state, reasoning = false, chosenLevel = null, reasoningModel = null)
        assertFalse(ui.shown, "toggle hidden")
        assertTrue(ui.alwaysOn)
        assertEquals(listOf("low", "medium", "high"), ui.levels)
        assertEquals("medium", ui.level, "default level")

        // turnModel should always send thinking=true
        val tm = ChatModels.turnModel(state, reasoning = false, chosenLevel = "low", reasoningModel = null)
        assertEquals(alwaysOn.id, tm.model)
        assertEquals(true, tm.thinking, "always thinking")
        assertEquals("low", tm.reasoningLevel)
    }

    @Test fun modelWithThinkingToggleKeepsCurrentBehavior() = runTest {
        val normal = LOCAL.copy(
            supportsThinking = true,
            reasoningLevels = listOf("low", "high"),
            defaultReasoningLevel = "high",
            thinkingToggle = true
        )
        val state = ModelChoiceState(models = listOf(normal), selected = normal.id)

        val ui = ChatModels.thinkingUi(state, reasoning = true, chosenLevel = null, reasoningModel = null)
        assertTrue(ui.shown)
        assertFalse(ui.alwaysOn)

        val tm = ChatModels.turnModel(state, reasoning = true, chosenLevel = "low", reasoningModel = null)
        assertEquals(true, tm.thinking)
        assertEquals("low", tm.reasoningLevel)

        val tmOff = ChatModels.turnModel(state, reasoning = false, chosenLevel = "low", reasoningModel = null)
        assertEquals(false, tmOff.thinking)
        assertNull(tmOff.reasoningLevel)
    }

    @Test fun jsonDecodingOfDefaultModel() {
        val json = """{"id":"main","label":"Main 27B","default":true,"vision":true,"thinking_toggle":false,"supports_thinking":true,"reasoning_levels":["low","medium"],"default_reasoning_level":"medium"}"""
        val model = BrainJson.decodeFromString(CodeModelInfo.serializer(), json)
        assertEquals("main", model.id)
        assertTrue(model.isDefault)
        assertTrue(model.vision)
        assertFalse(model.thinkingToggle)
        assertEquals(listOf("low", "medium"), model.reasoningLevels)
    }

    @Test fun isLocalServer() {
        val local = CodeModelInfo(id = "local", paid = false, cloud = false)
        val cloud = CodeModelInfo(id = "claude-x", paid = false, cloud = true)
        val paid = CodeModelInfo(id = "model-x", paid = true, cloud = false)

        assertTrue(ChatModels.isLocalServer(local))
        assertFalse(ChatModels.isLocalServer(cloud))
        assertFalse(ChatModels.isLocalServer(paid))
    }

    @Test fun locationTagsServerAndApiModels() {
        val local = CodeModelInfo(id = "local", paid = false, cloud = false)
        val cloud = CodeModelInfo(id = "claude-x", paid = false, cloud = true)
        val paid = CodeModelInfo(id = "model-x", paid = true, cloud = false)

        assertEquals(io.github.enricof64.eri.shared.history.ModelLocation.SERVER, ChatModels.location(local))
        assertEquals(io.github.enricof64.eri.shared.history.ModelLocation.API, ChatModels.location(cloud))
        assertEquals(io.github.enricof64.eri.shared.history.ModelLocation.API, ChatModels.location(paid))
    }

    // ── SPEC §123: one reasoning selector ─────────────────────────────────────

    private val qwen = ModelThinking(true, listOf("low", "medium", "high"), "high",
        reasoningOptions = listOf("off", "low", "medium", "high"), defaultReasoning = "off")

    @Test fun selectorListsOffThenLevelsAndSaysTheTruth() {
        val state = ModelChoiceState(auto = qwen)
        val off = ChatModels.thinkingUi(state, reasoning = false, chosenLevel = "low", reasoningModel = null)
        assertEquals(listOf("off", "low", "medium", "high"), off.options)
        assertEquals("off", off.option, "chip off: the chip says «No ragionamento»")
        assertFalse(off.on)
        val tmOff = ChatModels.turnModel(state, reasoning = false, chosenLevel = "low", reasoningModel = null)
        assertEquals(false, tmOff.thinking, "and the turn really sends thinking=false")

        val on = ChatModels.thinkingUi(state, reasoning = true, chosenLevel = null, reasoningModel = null)
        assertEquals("high", on.option, "on without a choice: the server's default level")
        assertTrue(on.on)
        assertEquals("low", ChatModels.thinkingUi(state, true, "low", null).option)
    }

    @Test fun pickMapsToToggleAndLevel() {
        assertEquals(false to null, ChatModels.pick("off"))
        assertEquals(true to null, ChatModels.pick("on"))
        assertEquals(true to "xhigh", ChatModels.pick("xhigh"))
    }

    @Test fun olderServerOptionsAreDerived() {
        val old = ModelThinking(true, listOf("low", "high"), "high")
        assertEquals(listOf("off", "low", "high"), old.options)
        assertEquals("off", old.startOption)
        val noLevels = ModelThinking(true)
        assertEquals(listOf("off", "on"), noLevels.options)
        assertEquals("on", ChatModels.option(noLevels, reasoning = true, chosenLevel = null))
        val always = ModelThinking(true, listOf("low", "medium"), "medium", thinkingToggle = false)
        assertEquals(listOf("low", "medium"), always.options)
        assertEquals("medium", always.startOption)
        assertEquals("medium", ChatModels.option(always, reasoning = false, chosenLevel = null), "always thinks: never off")
        assertEquals(emptyList<String>(), ModelThinking().options)
    }

    @Test fun noReasoningModelHidesTheSelector() {
        val state = ModelChoiceState(auto = qwen, models = listOf(LOCAL), selected = LOCAL.id)
        assertTrue(ChatModels.thinkingUi(state, true, null, null).options.isEmpty())
    }

    @Test fun legacyToggleBecomesTwoOptions() {
        val ui = ChatModels.thinkingUi(ModelChoiceState(), reasoning = true, chosenLevel = null, reasoningModel = "model-deep")
        assertEquals(listOf("off", "on"), ui.options)
        assertEquals("on", ui.option)
        val picked = ChatModels.thinkingUi(ModelChoiceState(models = listOf(LOCAL), selected = LOCAL.id), true, null, "model-deep")
        assertTrue(picked.options.isEmpty(), "a picked model without reasoning caps: no selector")
        assertTrue(ChatModels.thinkingUi(ModelChoiceState(), true, null, null).options.isEmpty())
    }

    @Test fun jsonDecodingOfReasoningOptions() {
        val json = """{"id":"m","supports_thinking":true,"reasoning_levels":["low","high"],"reasoning_options":["off","low","high"],"default_reasoning":"off"}"""
        val model = BrainJson.decodeFromString(CodeModelInfo.serializer(), json)
        assertEquals(listOf("off", "low", "high"), model.thinking.options)
        assertEquals("off", model.thinking.startOption)
    }
}
