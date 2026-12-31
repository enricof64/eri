// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.mail.SwipeAction
import io.github.enricof64.eri.ui.theme.BrainPalette

/** Which data colour tints a swipe tray; the tray itself is the colour at a low alpha, the icon and label stay in the text colour. */
internal enum class SwipeTone { AQUA, ROSE, LILAC, AMBER }

internal object MailPolish {
    /** Archive aqua, trash rose, snooze and read/unread lilac, star amber; [SwipeAction.NONE] has no tray. */
    fun toneOf(a: SwipeAction): SwipeTone? = when (a) {
        SwipeAction.ARCHIVE -> SwipeTone.AQUA
        SwipeAction.TRASH -> SwipeTone.ROSE
        SwipeAction.SNOOZE, SwipeAction.READ -> SwipeTone.LILAC
        SwipeAction.STAR -> SwipeTone.AMBER
        SwipeAction.NONE -> null
    }

    /** The same sender always gets the same tint: a stable hash of the lower-cased [seed] into one of [n] colours. */
    fun tintIndex(seed: String, n: Int): Int {
        if (n <= 0) return 0
        var h = 17
        for (ch in seed.trim().lowercase()) h = h * 31 + ch.code
        return ((h % n) + n) % n
    }

    /** The server's answer for an assistant-owned mailbox, where the spam filter does not run. */
    const val UNSUPPORTED = "mail.unsupported"

    /** Fraction of the undo-send window still left (1 = just sent, 0 = the message went out). */
    fun undoLeft(nowMs: Long, deadlineMs: Long, totalMs: Long): Float =
        if (totalMs <= 0L) 0f else ((deadlineMs - nowMs).toFloat() / totalMs).coerceIn(0f, 1f)
}

internal fun BrainPalette.tone(t: SwipeTone) = when (t) { SwipeTone.AQUA -> aqua; SwipeTone.ROSE -> rose; SwipeTone.LILAC -> lilac; SwipeTone.AMBER -> amber }
