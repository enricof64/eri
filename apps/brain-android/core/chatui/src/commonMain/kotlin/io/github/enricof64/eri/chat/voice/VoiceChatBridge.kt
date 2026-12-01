// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.voice

import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState

/** What the open conversation does with the turns of its voice chat. */
interface VoiceChatSink {
    /** The server understood the user: their message appears (with an empty answer being written). */
    fun heard(turnId: String, text: String)
    /** The answer so far (the whole text, not a delta). */
    fun answer(turnId: String, text: String)
    /** The turn ended (answered, cancelled or failed): the stored version replaces the live one. */
    fun finished(turnId: String, messageId: String? = null)
}

/**
 * Turns the voice session's state and events into chat messages: the
 * transcript becomes the user's message, the streamed answer the assistant's,
 * and the end of the turn a refresh from the archive. A turn nobody spoke in
 * (`done.empty`) never reaches the chat. Platform-free; feed it from ONE
 * coroutine.
 */
class VoiceChatBridge(private val sink: VoiceChatSink) {
    private val heard = LinkedHashSet<String>()
    private val finished = HashSet<String>()
    private val answers = HashMap<String, String>()

    fun onState(s: VoiceState) {
        val id = s.turnId ?: return
        if (id in finished) return
        if (id !in heard) {
            // the transcript of THIS turn (VoiceState.turnId changes together with it)
            if (s.transcript.isBlank() || s.phase == VoicePhase.HEARING || s.phase == VoicePhase.LISTENING) return
            heard += id
            sink.heard(id, s.transcript)
        }
        if (s.answer.isNotEmpty() && answers[id] != s.answer) {
            answers[id] = s.answer
            sink.answer(id, s.answer)
        }
    }

    fun onEvent(e: VoiceEvent) {
        if (e !is VoiceEvent.TurnCompleted) return
        val id = e.turnId
        if (id in finished) return
        finished += id
        answers.remove(id)
        if (id !in heard) {
            // nobody spoke (`done.empty`), or the transcript was never seen in a state snapshot
            if (e.userText.isBlank()) return
            heard += id
            sink.heard(id, e.userText)
        }
        // the final text may come with the event before the last state snapshot
        if (e.answer.isNotEmpty()) sink.answer(id, e.answer)
        sink.finished(id, e.messageId)
    }
}
