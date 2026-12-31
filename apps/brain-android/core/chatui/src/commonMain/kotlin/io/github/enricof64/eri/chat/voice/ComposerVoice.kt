// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.voice

/** What the big button at the end of the chat composer does now. */
enum class PrimaryAction {
    /** Send the text / attachments. */
    SEND,
    /** Empty composer: start a spoken conversation inside this chat. */
    VOICE_CHAT,
    /** An answer is being written: stop it. */
    STOP,
}

data class PrimaryButton(val action: PrimaryAction, val enabled: Boolean = true)

/** What the button at the end of the Code session composer does now (dictation only, no voice chat). */
enum class CodeComposerAction { SEND, DICTATE, STOP, RESUME }

/**
 * The composer's state machine, platform-free: the send button turns into
 * «voice chat» when there is nothing to send, and back into «send» as soon as
 * there is text. Tested in `ComposerVoiceTest`.
 */
object ComposerVoice {
    fun primary(text: String, hasAttachments: Boolean, busy: Boolean, voiceChatOffered: Boolean): PrimaryButton = when {
        busy -> PrimaryButton(PrimaryAction.STOP)
        text.isNotBlank() || hasAttachments -> PrimaryButton(PrimaryAction.SEND)
        voiceChatOffered -> PrimaryButton(PrimaryAction.VOICE_CHAT)
        else -> PrimaryButton(PrimaryAction.SEND, enabled = false)
    }

    /**
     * The voice chat needs the server (its STT, TTS and the conversation): not
     * offline, not while editing a question, not with a paid model still to
     * confirm, and only where this chat can be written to.
     */
    fun voiceChatOffered(online: Boolean, localRoute: Boolean, canSend: Boolean, editing: Boolean, paidPending: Boolean): Boolean =
        online && !localRoute && canSend && !editing && !paidPending

    /**
     * The mic stays next to the send button while there is text (the owner wants to dictate more into the same message);
     * only a platform without dictation hides it. The text in the field no longer matters.
     */
    fun micVisible(showDictation: Boolean): Boolean = showDictation

    /** Length of the mic/send morph of the primary button; 0 under reduce-motion (the button still swaps, nothing travels). */
    const val MORPH_MS = 160
    fun morphMs(reduce: Boolean): Int = if (reduce) 0 else MORPH_MS

    /** A light tick when the primary button swaps between voice chat and send (the stop swap is not a tick: the send already confirmed). */
    fun morphTick(from: PrimaryAction, to: PrimaryAction): Boolean =
        from != to && from != PrimaryAction.STOP && to != PrimaryAction.STOP

    /** Code: the running session's stop and the resume win while the field is empty; then dictation. */
    fun code(text: String, active: Boolean, canResume: Boolean): CodeComposerAction = when {
        text.isNotBlank() -> CodeComposerAction.SEND
        active -> CodeComposerAction.STOP
        canResume -> CodeComposerAction.RESUME
        else -> CodeComposerAction.DICTATE
    }
}
