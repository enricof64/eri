// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.AnswerMoment
import io.github.enricof64.eri.chat.ui.ApprovalCollapse
import io.github.enricof64.eri.chat.voice.ComposerVoice
import io.github.enricof64.eri.chat.voice.PrimaryAction
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ChatPolishLogicTest {
    @Test fun morphIsInstantUnderReduceMotion() {
        assertEquals(0, ComposerVoice.morphMs(true))
        assertEquals(ComposerVoice.MORPH_MS, ComposerVoice.morphMs(false))
    }

    @Test fun morphTickOnlyBetweenVoiceAndSend() {
        assertTrue(ComposerVoice.morphTick(PrimaryAction.VOICE_CHAT, PrimaryAction.SEND))
        assertTrue(ComposerVoice.morphTick(PrimaryAction.SEND, PrimaryAction.VOICE_CHAT))
        assertFalse(ComposerVoice.morphTick(PrimaryAction.SEND, PrimaryAction.SEND))
        assertFalse(ComposerVoice.morphTick(PrimaryAction.SEND, PrimaryAction.STOP))
        assertFalse(ComposerVoice.morphTick(PrimaryAction.STOP, PrimaryAction.VOICE_CHAT))
    }

    @Test fun answerReadyOnlyWhenAStreamingAnswerEndsCleanly() {
        assertTrue(AnswerMoment.shouldAnnounce(wasStreaming = true, streaming = false, hasText = true, isError = false))
        assertFalse(AnswerMoment.shouldAnnounce(false, false, true, false))   // history, never seen streaming
        assertFalse(AnswerMoment.shouldAnnounce(true, true, true, false))     // still writing
        assertFalse(AnswerMoment.shouldAnnounce(true, false, false, false))   // nothing to read
        assertFalse(AnswerMoment.shouldAnnounce(true, false, true, true))     // an error has its own text
    }

    @Test fun decidedApprovalFoldsUntilOpened() {
        assertFalse(ApprovalCollapse.collapsed(decided = false, expanded = false))
        assertTrue(ApprovalCollapse.collapsed(decided = true, expanded = false))
        assertFalse(ApprovalCollapse.collapsed(decided = true, expanded = true))
        assertTrue(ApprovalCollapse.canToggle(decided = true, hasBody = true))
        assertFalse(ApprovalCollapse.canToggle(decided = false, hasBody = true))
        assertFalse(ApprovalCollapse.canToggle(decided = true, hasBody = false))
    }
}
