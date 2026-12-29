// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The To sort screen's logic over a scripted backend (invented data: Nova Energy bills, Nonna's folder). */
class SortControllerTest {
    private class Sorting(private val inner: FilesBackend) : FilesBackend by inner {
        var status: SortStatus? = null
        var answers: Map<String, SortResult> = emptyMap()
        val moves = ArrayList<Triple<String, String, String?>>()
        val confirmed = ArrayList<Boolean>()
        var failMove: FilesError? = null
        var needConfirmFor: Set<String> = emptySet()
        override suspend fun sortStatus() = status
        var openedWith: String? = null
        override suspend fun sortOpen(locale: String?): SortStatus { openedWith = locale; return status ?: throw FilesError.Unsupported() }
        override suspend fun sortSuggest(itemIds: List<String>) = itemIds.mapNotNull { answers[it] }
        override suspend fun sortMove(itemId: String, space: String, folderId: String?, confirmAudience: Boolean): FileItem {
            failMove?.let { throw it }
            if (folderId in needConfirmFor && !confirmAudience) throw FilesError.Other("confirm_audience", 409)
            moves += Triple(itemId, space, folderId); confirmed += confirmAudience
            return FileItem(itemId, "moved.pdf")
        }
    }

    private fun item(id: String) = FileItem(id, "$id.pdf", size = 10)
    private fun sug(folder: String, shared: Boolean = false) = SortSuggestion("alice", folder, "Home/$folder", 0.9, "same_correspondent", 3, "", shared)
    private fun result(id: String, vararg s: SortSuggestion) = SortResult(id, "$id.pdf", "done", null, s.toList())

    private fun backend(vararg ids: String) = Sorting(FakeBackend()).apply {
        status = SortStatus(true, "off", SortFolder("alice", "inbox", "To sort"), ids.size, ids.map { item(it) })
        answers = ids.associateWith { result(it, sug("bills")) }
    }

    @Test fun aServerWithoutTheFeatureIsUnavailableAndTheBadgeIsZero() = runTest {
        val b = Sorting(FakeBackend())
        val c = SortController(b)
        c.load()
        assertEquals(SortController.Phase.UNAVAILABLE, c.state.value.phase)
        assertEquals(0, c.badge())
    }

    @Test fun openingTheFolderCarriesTheAppLanguageAndGivesTheDestinationOfAnAdd() = runTest {
        val b = backend("a")
        val folder = SortController(b, "it").open()
        assertEquals("it", b.openedWith)
        assertEquals("alice", folder?.space)
        assertEquals("To sort", folder?.path)
    }

    @Test fun suggestingNeverMovesAnything() = runTest {
        val b = backend("a", "b")
        val c = SortController(b)
        c.load()
        assertEquals(2, c.state.value.count)
        assertEquals(2, c.state.value.unsuggested.size)
        c.suggest()
        assertTrue(c.state.value.rows.all { it.suggested && it.top?.folderId == "bills" })
        assertTrue(b.moves.isEmpty())
        assertEquals(2, c.state.value.count)
    }

    @Test fun oneTapMovesOneFileAndTheRowGoes() = runTest {
        val b = backend("a", "b")
        val c = SortController(b)
        c.load(); c.suggest()
        assertTrue(c.move("a", c.state.value.rows.first().top!!))
        assertEquals(listOf(Triple<String, String, String?>("a", "alice", "bills")), b.moves)
        assertEquals(listOf("b"), c.state.value.rows.map { it.id })
        assertEquals(1, c.state.value.moved)
    }

    @Test fun aSharedPlaceAsksFirstAndMovesOnlyAfterTheConfirmation() = runTest {
        val b = backend("a").apply { answers = mapOf("a" to result("a", sug("family", shared = true))); needConfirmFor = setOf("family") }
        val c = SortController(b)
        c.load(); c.suggest()
        val s = c.state.value.rows.single().top!!
        assertFalse(c.move("a", s))
        assertEquals(SortTarget("alice", "family"), c.state.value.rows.single().confirm)
        assertTrue(b.moves.isEmpty())
        assertTrue(c.move("a", s, confirmed = true))
        assertEquals(listOf(true), b.confirmed)
        assertTrue(c.state.value.rows.isEmpty())
    }

    @Test fun aBulkMoveTakesTheSureOnesAndLeavesSharedAndUnansweredForTheWeeklyTap() = runTest {
        val b = backend("a", "b", "c").apply {
            answers = mapOf("a" to result("a", sug("bills")), "b" to result("b", sug("family", shared = true)), "c" to result("c"))
        }
        val c = SortController(b)
        c.load(); c.suggest(); c.selectAllSuggested()
        assertEquals(setOf("a", "b"), c.state.value.selected)
        c.moveSelected()
        assertEquals(listOf("a"), b.moves.map { it.first })
        assertEquals(1, c.state.value.needConfirm)
        assertEquals(setOf("b", "c"), c.state.value.rows.map { it.id }.toSet())
        assertTrue(c.state.value.selected.isEmpty())
    }

    @Test fun skipHidesTheFileForTheSessionAndARefreshKeepsWhatWasAnswered() = runTest {
        val b = backend("a", "b")
        val c = SortController(b)
        c.load(); c.suggest(listOf("a"))
        c.skip("b")
        c.load()
        assertEquals(listOf("a"), c.state.value.rows.map { it.id })
        assertTrue(c.state.value.rows.single().suggested)
        assertEquals(0, b.moves.size)
    }

    @Test fun aFailedMoveKeepsTheRowAndSaysWhy() = runTest {
        val b = backend("a").apply { failMove = FilesError.Forbidden() }
        val c = SortController(b)
        c.load(); c.suggest()
        assertFalse(c.move("a", c.state.value.rows.single().top!!))
        val r = c.state.value.rows.single()
        assertIs<FilesError.Forbidden>(r.error)
        assertEquals(SortController.Busy.IDLE, r.busy)
        assertNull(r.confirm)
        assertNotNull(r.item)
    }

    @Test fun aListThatCannotBeReadIsFailedNotEmpty() = runTest {
        val b = object : FilesBackend by FakeBackend() {
            override suspend fun sortStatus(): SortStatus? = throw FilesError.Unreachable()
        }
        val c = SortController(b)
        c.load()
        assertEquals(SortController.Phase.FAILED, c.state.value.phase)
        assertEquals(0, c.badge())
    }
}
