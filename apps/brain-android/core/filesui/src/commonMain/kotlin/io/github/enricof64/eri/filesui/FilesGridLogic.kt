// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.PreviewKind

/** The pure decisions of the grid view and of the wide layout: no drawing, so a plain JVM test runs them. */
object FilesGridLogic {
    /** The width from which the list and the preview sit side by side (the same breakpoint as the mail app). */
    const val WIDE_DP = 840

    /** The share of the files that must be pictures for the grid to be the first view of a folder, in percent. */
    const val MOSTLY_PERCENT = 60

    fun isWide(widthDp: Int): Boolean = widthDp >= WIDE_DP

    private fun isPicture(e: Entry): Boolean = !e.item.isDir && FileKinds.of(e.item.name) == PreviewKind.IMAGE

    /** Whether the folder has a picture at all: without one the grid has nothing to show, so its switch is not offered. */
    fun hasPictures(entries: List<Entry>): Boolean = entries.any(::isPicture)

    /** Whether the folder is mostly pictures: the view it opens in until the person chooses one. Folders do not count either way. */
    fun mostlyPictures(entries: List<Entry>): Boolean {
        val files = entries.filter { !it.item.isDir }
        if (files.isEmpty()) return false
        return files.count(::isPicture) * 100 >= files.size * MOSTLY_PERCENT
    }

    /** The choice: 0 = automatic, 1 = list, 2 = grid. A folder with no picture is always a list. */
    fun useGrid(choice: Int, entries: List<Entry>): Boolean =
        hasPictures(entries) && (choice == CHOICE_GRID || (choice == CHOICE_AUTO && mostlyPictures(entries)))

    const val CHOICE_AUTO = 0
    const val CHOICE_LIST = 1
    const val CHOICE_GRID = 2

    /** What a tap on the switch chooses: the other view of the one on screen. */
    fun toggled(showingGrid: Boolean): Int = if (showingGrid) CHOICE_LIST else CHOICE_GRID

    /** Whether the next page is due: the last visible row is within [lookahead] rows of the end. */
    fun nearEnd(total: Int, lastVisible: Int, lookahead: Int): Boolean = total > 0 && lastVisible >= total - 1 - lookahead
}
