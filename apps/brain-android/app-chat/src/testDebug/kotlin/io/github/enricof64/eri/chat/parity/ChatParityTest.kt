// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.parity

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.foundation.layout.padding
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ModelChoiceState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.history.HistoryState
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chat.ui.ConversationPaneActions
import io.github.enricof64.eri.chat.ui.ConversationPaneModel
import io.github.enricof64.eri.chat.ui.HistoryPane
import io.github.enricof64.eri.chat.ui.HistoryPaneActions
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.offline.pendingTailItems
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * ERI Chat, real Android screens (ConversationPane, HistoryPane) on the data the iOS app's `-eriDevFixture` serves
 * (`FixtureChatBackend` in :core:chatui, shared: the very same answer text with the table and the code block).
 * Android's conversation list is the history drawer, so that is what stands in for the iOS list screen.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w402dp-h874dp-xxhdpi")
class ChatParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    private fun shoot(state: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                // a Surface like every MainActivity (it sets the default content colour)
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { content() }
            }
        }
        Parity.shoot(rule, "chat", state, lang, dark)
    }

    @Test fun conversation() = shoot("conversation") { ConversationPane(Fx.model(), Fx.actions(), Modifier) }
    @Test fun newChat() = shoot("new-chat") { ConversationPane(Fx.model(empty = true), Fx.actions(), Modifier) }

    // SPEC §712: the composer's image mode (a NEW state: the states above must not move when the server offers nothing)
    @Test fun imageMode() = shoot("image-mode") { ConversationPane(Fx.model(empty = true, imageMode = true), Fx.actions(), Modifier) }

    // SPEC §281: the email card in an answer, in its three states (FixtureMailApi: invented people, nothing is sent)
    @Test fun mailDraft() = shoot("mail-draft") { MailFx.card("draft", lang) }
    @Test fun mailSending() = shoot("mail-sending") { MailFx.card("sending", lang) }
    @Test fun mailSent() = shoot("mail-sent") { MailFx.card("sent", lang) }

    // SPEC §312: the grouped approval card (five invented requests, one of higher risk), closed and open
    @Test fun approvalGroup() = shoot("approval-group") { ApprovalFx.group(lang, open = false) }
    @Test fun approvalGroupOpen() = shoot("approval-group-open") { ApprovalFx.group(lang, open = true) }

    @Test fun outcomeRow() = shoot("outcome-row") { ApprovalFx.outcome(lang, batch = false) }
    @Test fun outcomeGroup() = shoot("outcome-group") { ApprovalFx.outcome(lang, batch = true) }
    @Test fun turnTimeline() = shoot("turn-timeline") { ApprovalFx.timeline(lang) }

    @Test fun progressList() = shoot("progress-list") { ApprovalFx.progress(lang, all = false) }

    // SPEC §713: the temporary chat (a NEW state; the states above must not move)
    // SPEC §713, plan B3: the temporary chat on the shared pane (banner with End, back arrow, nothing saved)
    @Test fun temporaryPane() = shoot("temporary-pane") {
        ConversationPane(Fx.model(slots = io.github.enricof64.eri.chat.ui.ConversationSlots(temporary = true, banner = {
            io.github.enricof64.eri.chat.temporary.TemporaryBanner(onEnd = {})
        })), Fx.actions().let { a -> Fx.actionsWithBack() }, Modifier)
    }
    @Test fun temporaryChatMenu() = shoot("temporary-chat-menu") {
        // the ⋮ popup of a normal chat with the new entry (the same pane as `conversation`, with the action offered)
        ConversationPane(Fx.model(), Fx.actions(temporary = true), Modifier, popupOpen = true)
    }

    // SPEC §767: the queue of messages written offline (NEW states; the states above must not move): the banner, a message waiting, one being sent, one that failed
    @Test fun offlineQueue() = shoot("offline-queue") {
        val errs = io.github.enricof64.eri.chatui.rememberChatErrorTexts()
        val waiting = QueueFx.waiting()
        ConversationPane(Fx.model(online = false, queuesOffline = true, slots = io.github.enricof64.eri.chat.ui.ConversationSlots(
            tailVisible = true, listTail = { pendingTailItems(waiting, errs, QueueFx.Ctl) })), Fx.actions(), Modifier)
    }
    @Test fun listWaiting() = shoot("list-waiting") {
        val errs = io.github.enricof64.eri.chatui.rememberChatErrorTexts()
        val waiting = QueueFx.waiting()
        ConversationPane(Fx.model(), Fx.actions(), Modifier)
        Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.45f)))
        val chats = FixtureChatBackend.FIXTURE_CHATS
        HistoryPane(HistoryState(items = chats), chats.first().id, "ERI Chat", false, Fx.historyActions, Modifier.width(300.dp).fillMaxHeight(),
            waiting = { io.github.enricof64.eri.chatui.offline.PendingListSection(waiting, errs, QueueFx.Ctl) })
    }

    @Test fun list() = shoot("list") {
        ConversationPane(Fx.model(), Fx.actions(), Modifier)
        Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.45f)))
        val chats = FixtureChatBackend.FIXTURE_CHATS
        HistoryPane(HistoryState(items = chats), chats.first().id, "ERI Chat", false, Fx.historyActions, Modifier.width(300.dp).fillMaxHeight())
    }
}

/** Invented waiting messages for the queue's states. */
private object QueueFx {
    object Ctl : io.github.enricof64.eri.chatui.offline.PendingController {
        override fun retryPending(turnId: String) {}
        override fun sendPendingNow() {}
        override fun cancelPending(turnId: String) {}
    }
    fun waiting() = listOf(
        io.github.enricof64.eri.chatui.offline.PendingMessage(turnId = "w1", conversationId = "fx-long", text = "Remind me to call the dentist tomorrow morning", createdAtMs = 1,
            errorKind = "NETWORK"),
        io.github.enricof64.eri.chatui.offline.PendingMessage(turnId = "w2", conversationId = "fx-long", text = "And book the car service for next week", createdAtMs = 2,
            state = io.github.enricof64.eri.chatui.offline.PendingState.SENDING),
        io.github.enricof64.eri.chatui.offline.PendingMessage(turnId = "w3", conversationId = "fx-long", text = "Thanks, that is all", createdAtMs = 3,
            state = io.github.enricof64.eri.chatui.offline.PendingState.FAILED),
    )
}

private object MailFx {
    @Composable fun card(start: String, lang: String) {
        val strings = io.github.enricof64.eri.chatui.mailcard.MailCardStrings.forLanguage(lang)
        val api = io.github.enricof64.eri.chatui.FixtureMailApi(start)
        val ref = FixtureChatBackend.FIXTURE_MAIL_REF
        val controller = remember {
            val view = kotlinx.coroutines.runBlocking { api.get(ref.id) }
            io.github.enricof64.eri.chatui.mailcard.MailCardController(
                io.github.enricof64.eri.chatui.mailcard.MailCardState(view, ref.nonce), api, { 0L }, strings::errorOf)
        }
        Box(Modifier.fillMaxSize().padding(16.dp)) {
            io.github.enricof64.eri.chatui.mailcard.MailCardPanel(controller, strings, nowMs = { 0L })
        }
    }
}

internal object Fx {
    private val chat = FixtureChatBackend.FIXTURE_CHATS.first()

    fun model(empty: Boolean = false, imageMode: Boolean = false, slots: io.github.enricof64.eri.chat.ui.ConversationSlots? = null,
              extras: io.github.enricof64.eri.chat.ui.ConversationExtras? = null, online: Boolean = true, queuesOffline: Boolean = false): ConversationPaneModel {
        val msgs = if (empty) emptyList() else listOf(
            UiMessage("u1", Role.USER, "Show me a small Kotlin example, a checklist and a comparison table."),
            UiMessage("a1", Role.ASSISTANT, FixtureChatBackend.FIXTURE_ANSWER),
        )
        val state = ConversationState(conversation = if (empty) null else HistoryConversation(chat.id, title = chat.title), messages = msgs)
        return ConversationPaneModel(
            state, emptyList(), null, reasoning = false, reasoningModel = "eri-high", assistantName = "ERI", online = online, project = null,
            agents = emptyList(), agent = null,
            modelChoice = ModelChoiceState(models = listOf(CodeModelInfo("eri", "ERI"), CodeModelInfo("eri-high", "ERI reasons"))),
            voiceChatOffered = true, slots = slots, extras = extras, queuesOffline = queuesOffline,
            imageMode = if (!imageMode) io.github.enricof64.eri.chat.conversation.ImageModeUi() else io.github.enricof64.eri.chat.conversation.ImageModeUi(
                offer = io.github.enricof64.eri.shared.history.ImageModelOffer(true, "local-image", listOf(
                    io.github.enricof64.eri.shared.history.ImageModelInfo("local-image", "local-image", isDefault = true),
                    io.github.enricof64.eri.shared.history.ImageModelInfo("cloud-image", "cloud-image", paid = true))),
                active = true, picked = "cloud-image"),
        )
    }

    fun actionsWithBack() = actions(back = true)
    fun actions(temporary: Boolean = false, back: Boolean = false): ConversationPaneActions = ConversationPaneActions(
        onTemporaryChat = if (temporary) ({}) else null,
        onBack = if (back) ({}) else null,
        onMenu = if (back) null else ({}), onSend = { true }, onStop = {}, onLoadOlder = {}, onRetry = {}, onAttach = {}, onRemoveAttachment = {},
        onCancelEdit = {}, onRename = {}, onPin = {}, onArchive = {}, onMove = {}, onExport = {}, onDelete = {}, onPromoteAll = {}, onNotice = {},
        message = MessageActions(onCopy = {}, onShare = {}, onEdit = {}, onRegenerate = {}, onReadAloud = {}, onSwitchBranch = null, onPromote = null),
        onAnswerAsk = { _, _ -> }, onCondense = {}, onShowThinking = {},
    )

    val historyActions = HistoryPaneActions(
        onNewChat = {}, onOpen = {}, onCategory = {}, onScope = {}, onArchived = {}, onProject = {}, onQuery = {}, onLoadMore = {}, onRetry = {},
        onEditProject = {}, onDeleteProject = {}, onRename = {}, onPin = { _, _ -> }, onArchive = { _, _ -> }, onMove = {}, onDelete = {},
        onOpenStudio = {}, onOpenCode = {},
    )
}
