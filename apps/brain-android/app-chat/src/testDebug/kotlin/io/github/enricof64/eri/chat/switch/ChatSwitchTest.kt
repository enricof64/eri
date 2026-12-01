// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.switch

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.getBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chat.ui.ConversationPaneActions
import io.github.enricof64.eri.chat.ui.ConversationPaneModel
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Opening a conversation on the real pane: the header has the same place in the skeleton and in the loaded
 * conversation, and the loaded pane shows the end of the chat after the switch (a behaviour check: it passes with the
 * old scroll effect too, so it does not by itself prove the initial-index change).
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w402dp-h874dp-xxhdpi")
class ChatSwitchTest {
    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(io.github.enricof64.eri.chat.parity.Parity.env("en", false)).around(rule)

    private val chat = HistoryConversation("c1", title = "Garden plan")
    private val opening = ConversationState(conversation = chat, loading = true)
    private val loaded = ConversationState(conversation = chat, messages = (1..40).map {
        UiMessage("m$it", if (it % 2 == 1) Role.USER else Role.ASSISTANT, "message number $it " + "word ".repeat(30))
    })

    private fun model(s: ConversationState) = ConversationPaneModel(s, emptyList(), null, reasoning = false, reasoningModel = null,
        assistantName = "ERI", online = true, project = null)

    private val actions = ConversationPaneActions(
        onMenu = {}, onSend = { true }, onStop = {}, onLoadOlder = {}, onRetry = {}, onAttach = {}, onRemoveAttachment = {},
        onCancelEdit = {}, onRename = {}, onPin = {}, onArchive = {}, onMove = {}, onExport = {}, onDelete = {}, onPromoteAll = {}, onNotice = {},
        message = MessageActions(onCopy = {}, onShare = {}, onEdit = {}, onRegenerate = {}, onReadAloud = {}, onSwitchBranch = null, onPromote = null),
        onAnswerAsk = { _, _ -> }, onCondense = {}, onShowThinking = {},
    )

    @Test fun theHeaderDoesNotMoveBetweenTheSkeletonAndTheLoadedPane() {
        val state = mutableStateOf(opening)
        rule.setContent {
            BrainTheme(ThemeMode.LIGHT) { ConversationPane(model(state.value), actions, Modifier.fillMaxSize()) }
        }
        rule.waitForIdle()
        val before = rule.onNodeWithText("Garden plan").getBoundsInRoot()
        state.value = loaded
        rule.waitForIdle()
        assertEquals(before, rule.onNodeWithText("Garden plan").getBoundsInRoot())
    }

    @Test fun theLoadedPaneShowsItsEndRightAfterTheSwitch() {
        val state = mutableStateOf(opening)
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(ThemeMode.LIGHT) { ConversationPane(model(state.value), actions, Modifier.fillMaxSize()) }
        }
        state.value = loaded
        // one frame: composition + measure, before any effect ran its scroll
        rule.mainClock.advanceTimeByFrame()
        rule.onNodeWithText("message number 40", substring = true).assertIsDisplayed()
    }
}
