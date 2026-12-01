// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

/**
 * What a Code session folds on a small screen (SPEC §148): the header's
 * details (chips, path, autonomy and budget lines) and the live bars above
 * the composer (activity + terminal). Pure, unit-tested; the composables only
 * read it.
 *
 * - Narrow window (< [NARROW_DP] dp, a foldable's cover screen, a phone):
 *   folded by default, one tap opens.
 * - Keyboard open: always folded — the composer and the messages come first —
 *   unless the person opens them again while typing ([imeOverride]); that
 *   override ends when the keyboard closes.
 * - Wide window: open by default; the person's choice wins.
 */
object CodeFold {
    const val NARROW_DP = 600

    fun narrow(widthDp: Int): Boolean = widthDp < NARROW_DP

    /**
     * Open or folded. [userChoice] = the person's last tap with the keyboard
     * closed (null = never tapped); [imeOverride] = opened again while typing.
     */
    fun open(userChoice: Boolean?, narrow: Boolean, imeVisible: Boolean, imeOverride: Boolean = false): Boolean =
        if (imeVisible) imeOverride else userChoice ?: !narrow

    /** The state after a tap on the toggle. */
    fun toggle(s: State, narrow: Boolean, imeVisible: Boolean): State {
        val now = open(s.userChoice, narrow, imeVisible, s.imeOverride)
        return if (imeVisible) s.copy(imeOverride = !now) else s.copy(userChoice = !now)
    }

    /** The keyboard closed: the override while typing is over. */
    fun imeClosed(s: State): State = s.copy(imeOverride = false)

    data class State(val userChoice: Boolean? = null, val imeOverride: Boolean = false) {
        fun open(narrow: Boolean, imeVisible: Boolean): Boolean = open(userChoice, narrow, imeVisible, imeOverride)
    }
}
