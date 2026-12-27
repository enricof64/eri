// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.voice

/**
 * «Call the assistant» from another app of the family (ERI Telefono's Favourites row) opens ERI Chat's voice mode. When that
 * call ends (red button, system hang-up) the chat page must not stay open in front of the caller: ERI Chat goes back
 * to the app that asked. Armed when the voice chat is started through the door, consumed once when it ends. Pure, tested.
 */
class VoiceDoor {
    private var armed = false

    /** The next end of the voice chat returns to the caller. */
    fun arm() { armed = true }

    /** A new chat that did not come through the door forgets it. */
    fun disarm() { armed = false }

    /** The voice chat ended: true once if it came through the door. */
    fun consumeOnEnd(): Boolean = armed.also { armed = false }

    /** What returning means: the screen that hosts the chat sends its task to the back. Set by the activity, cleared with it. */
    @Volatile var onReturn: (() -> Unit)? = null

    /** Called when the voice chat ends. */
    fun ended() { if (consumeOnEnd()) onReturn?.invoke() }

    companion object {
        /** Process-wide: the voice chat object and the activity live apart. */
        val shared = VoiceDoor()
    }
}
