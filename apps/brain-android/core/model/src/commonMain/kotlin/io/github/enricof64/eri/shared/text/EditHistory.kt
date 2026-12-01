// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/**
 * Undo / redo for a text field the app edits itself (the toolbar acts on the text, so the platform's own undo cannot be relied on).
 * Typing a word is ONE step: consecutive single-character changes of the same kind are merged; a toolbar action, a paste, a
 * deletion after typing or a newline starts a new step.
 */
class EditHistory(initial: MdEditResult, private val limit: Int = 200) {
    private val undoStack = ArrayList<MdEditResult>()
    private val redoStack = ArrayList<MdEditResult>()
    private var current = initial
    private var typing = false

    val canUndo: Boolean get() = undoStack.isNotEmpty()
    val canRedo: Boolean get() = redoStack.isNotEmpty()

    /** [next] is what the field holds now; [typed] = it came from the keyboard (a one-character edit), not a toolbar action. */
    fun record(next: MdEditResult, typed: Boolean) {
        if (next.text == current.text) { current = next; return }
        val oneChar = typed && kotlin.math.abs(next.text.length - current.text.length) == 1
        val joins = oneChar && typing && next.text.lastOrNull()?.let { it != '\n' } != false &&
            (next.text.length > current.text.length) == lastGrew
        if (!joins) {
            undoStack += current
            if (undoStack.size > limit) undoStack.removeAt(0)
        }
        lastGrew = next.text.length > current.text.length
        typing = oneChar
        redoStack.clear()
        current = next
    }

    private var lastGrew = true

    fun undo(): MdEditResult? {
        if (undoStack.isEmpty()) return null
        redoStack += current
        current = undoStack.removeAt(undoStack.lastIndex)
        typing = false
        return current
    }

    fun redo(): MdEditResult? {
        if (redoStack.isEmpty()) return null
        undoStack += current
        current = redoStack.removeAt(redoStack.lastIndex)
        typing = false
        return current
    }
}
