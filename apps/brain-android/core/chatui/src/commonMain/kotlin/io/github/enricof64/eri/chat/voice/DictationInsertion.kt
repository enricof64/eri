// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.voice

/** A field's text after a dictation landed in it, and where the cursor goes (right after the dictated words). */
data class DictationInserted(val text: String, val cursor: Int)

/**
 * Where dictated text lands in a composer that already has typed text, platform-free (tested in `DictationInsertionTest`).
 * The dictation never replaces what was typed: it goes at the cursor, or at the end when the field is not focused.
 */
object DictationInsertion {
    /**
     * The insertion point: the end of the selection while the field has focus (a selected range is kept, the words go
     * after it), the end of the text otherwise. Out-of-range selections are clamped.
     */
    fun point(text: String, selectionStart: Int, selectionEnd: Int, focused: Boolean): Int =
        if (!focused) text.length else maxOf(selectionStart, selectionEnd).coerceIn(0, text.length)

    /**
     * [said] put into [text] at [at]: one space where the new words would touch a word on either side (none next to
     * a space or a line break), nothing changes for an empty transcript.
     */
    fun insert(text: String, at: Int, said: String): DictationInserted {
        val p = at.coerceIn(0, text.length)
        val t = said.trim()
        if (t.isEmpty()) return DictationInserted(text, p)
        val head = text.substring(0, p)
        val tail = text.substring(p)
        val lead = if (head.isEmpty() || head.last().isWhitespace()) "" else " "
        val trail = if (tail.isEmpty() || tail.first().isWhitespace()) "" else " "
        val cursor = head.length + lead.length + t.length
        return DictationInserted(head + lead + t + trail + tail, cursor)
    }

    /** What is drawn tentatively (muted) at [at] while the words are still being said: the text that [insert] would add. */
    fun tentative(text: String, at: Int, partial: String): String {
        val p = at.coerceIn(0, text.length)
        return insert(text, p, partial).text.let { it.substring(p, it.length - (text.length - p)) }
    }
}
