// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileItem
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The grid view and the wide layout: when the grid is offered, when it is the first view, and where the wide layout starts. */
class FilesGridLogicTest {
    private fun file(name: String) = Entry(FileItem(id = "i-$name", name = name, size = 10), "/$name")
    private fun dir(name: String) = Entry(FileItem(id = "d-$name", name = name, isDir = true), "/$name")

    @Test fun wideStartsAt840() {
        assertFalse(FilesGridLogic.isWide(839)); assertTrue(FilesGridLogic.isWide(840)); assertTrue(FilesGridLogic.isWide(1280))
    }

    @Test fun aFolderWithoutPicturesIsAlwaysAList() {
        val docs = listOf(file("a.pdf"), file("b.txt"), dir("sub"))
        assertFalse(FilesGridLogic.hasPictures(docs))
        for (c in 0..2) assertFalse(FilesGridLogic.useGrid(c, docs))
        assertFalse(FilesGridLogic.useGrid(FilesGridLogic.CHOICE_GRID, emptyList()))
    }

    @Test fun mostlyPicturesOpensAsGridUntilTheChoiceSaysOtherwise() {
        val photos = listOf(file("a.jpg"), file("b.png"), file("c.jpeg"), file("notes.txt"), dir("sub"))
        assertTrue(FilesGridLogic.mostlyPictures(photos))
        assertTrue(FilesGridLogic.useGrid(FilesGridLogic.CHOICE_AUTO, photos))
        assertFalse(FilesGridLogic.useGrid(FilesGridLogic.CHOICE_LIST, photos))
    }

    @Test fun fewPicturesStayAListButTheGridCanBeChosen() {
        val mixed = listOf(file("a.jpg"), file("b.pdf"), file("c.pdf"), file("d.txt"))
        assertFalse(FilesGridLogic.mostlyPictures(mixed))
        assertFalse(FilesGridLogic.useGrid(FilesGridLogic.CHOICE_AUTO, mixed))
        assertTrue(FilesGridLogic.useGrid(FilesGridLogic.CHOICE_GRID, mixed))
    }

    @Test fun theSwitchChoosesTheOtherView() {
        assertEquals(FilesGridLogic.CHOICE_LIST, FilesGridLogic.toggled(true))
        assertEquals(FilesGridLogic.CHOICE_GRID, FilesGridLogic.toggled(false))
    }

    @Test fun nextPageIsDueWithinTheLookahead() {
        assertFalse(FilesGridLogic.nearEnd(0, -1, 5))
        assertFalse(FilesGridLogic.nearEnd(20, 10, 5))
        assertTrue(FilesGridLogic.nearEnd(20, 14, 5))
        assertTrue(FilesGridLogic.nearEnd(3, 0, 5))
    }
}
