// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.shared.assist.voice.TurnOptions
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** What is said in the voice chat becomes messages of the open chat (SPEC 725). Invented data only. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatVoiceHostTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private class Hook : ChatVoiceHook {
        var plain: String? = "unset"
        var conversation: String? = "unset"
        var options: (() -> TurnOptions)? = null
        var onVoice: ((Flow<VoiceState>, Flow<VoiceEvent>?) -> Unit)? = null
        var ended = 0
        override fun end() { ended++ }
        override fun start(conversationId: String?) { plain = conversationId }
        override fun start(conversationId: String?, turnOptions: (() -> TurnOptions)?, onVoice: (Flow<VoiceState>, Flow<VoiceEvent>?) -> Unit) {
            conversation = conversationId; options = turnOptions; this.onVoice = onVoice
        }
    }

    private fun TestScope.host(hook: ChatVoiceHook) = ChatHost(
        backend = FixtureChatBackend(pieceDelayMs = 0, filters = true), scope = scope,
        hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", voice = hook,
    )

    @Test fun theMicrophoneOnANewChatCreatesItAndHandsTheOptionsToTheHook() = runTest {
        val hook = Hook()
        val c = host(hook)
        c.newChat(); advanceUntilIdle()
        c.startVoice(); advanceUntilIdle()
        assertNotNull(hook.conversation, "the chat exists before the first spoken turn")
        assertTrue(hook.conversation != "unset" && hook.plain == "unset", "the extended start, not the plain one")
        assertNotNull(hook.options)
        assertEquals(hook.conversation, hook.options!!().conversationId, "the turn options name the same chat")
        assertEquals(hook.conversation, c.state.value.conversation.conversation?.id)
    }

    @Test fun leavingTheHostEndsTheOpenVoiceChat() = runTest {
        val hook = Hook()
        val c = host(hook)
        c.newChat(); advanceUntilIdle()
        c.close()
        assertEquals(1, hook.ended, "a profile switch or sign-out must not leave the microphone and socket to the next account")
    }

    @Test fun aSpokenTurnAndItsAnswerAreMessagesOfTheChatAndAnApprovalIsACard() = runTest {
        val c = host(Hook())
        c.newChat(); advanceUntilIdle()
        c.conv.voiceChatConversation(); advanceUntilIdle()
        val state = MutableStateFlow(VoiceState(turnId = "t1"))
        val events = MutableSharedFlow<VoiceEvent>(extraBufferCapacity = 4)
        c.attachVoice(state, events); advanceUntilIdle()
        state.value = state.value.copy(phase = VoicePhase.THINKING, transcript = "What is the weather tomorrow?"); advanceUntilIdle()
        state.value = state.value.copy(phase = VoicePhase.SPEAKING, answer = "Sunny."); advanceUntilIdle()
        val msgs = c.conv.state.value.messages
        assertEquals("What is the weather tomorrow?", msgs.first { it.role == Role.USER }.text)
        assertEquals("Sunny.", msgs.first { it.role == Role.ASSISTANT }.text)
        assertTrue(msgs.first { it.role == Role.ASSISTANT }.streaming, "still being said")
        events.emit(VoiceEvent.ApprovalRequested(FixtureChatBackend.FIXTURE_APPROVAL_SINGLE.copy(conversationId = null))); advanceUntilIdle()
        assertEquals(1, c.conv.approvals.value.cards.size)
    }

    @Test fun aTurnNobodySpokeInNeverReachesTheChat() = runTest {
        val c = host(Hook())
        c.newChat(); advanceUntilIdle()
        c.conv.voiceChatConversation(); advanceUntilIdle()
        val events = MutableSharedFlow<VoiceEvent>(extraBufferCapacity = 4)
        c.attachVoice(MutableStateFlow(VoiceState()), events); advanceUntilIdle()
        events.emit(VoiceEvent.TurnCompleted("t9", "", "", null, null, emptyList())); advanceUntilIdle()
        assertTrue(c.conv.state.value.messages.none { it.turnId == "t9" })
        assertNull(c.conv.state.value.messages.firstOrNull { it.role == Role.USER && it.text.isBlank() })
    }
}
