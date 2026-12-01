// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.InMemoryNoteStore
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.ui.EditorViewModel
import io.github.enricof64.eri.notes.ui.NotesListViewModel
import io.github.enricof64.eri.notes.ui.SaveState
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class NotesViewModelsTest {
    private val dispatcher = StandardTestDispatcher()
    private val store = InMemoryNoteStore()
    private var changes = 0
    private var ids = 0

    @BeforeTest fun setUp() { Dispatchers.setMain(dispatcher) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun TestScope.editor(id: String) =
        EditorViewModel(store, id, { changes++ }, { 500L }, persistScope = backgroundScope, debounceMs = 600)

    private suspend fun synced(id: String, content: String, category: String = "") =
        store.insert(LocalNote(id, remoteId = id.hashCode().toLong(), etag = "e", title = content.lines().first(),
            content = content, category = category, modified = 100))

    @Test fun autosaveIsDebouncedAndMarksDirty() = runTest(dispatcher) {
        synced("n1", "Shopping\n- [ ] bread")
        val vm = editor("n1")
        runCurrent()
        assertEquals(SaveState.SYNCED, vm.state.value.save)

        vm.onText("Shopping\n- [ ] bread\n- [ ] milk")
        assertEquals(SaveState.EDITING, vm.state.value.save)
        advanceTimeBy(300)
        vm.onText("Shopping list\n- [ ] bread\n- [ ] milk")
        advanceTimeBy(300)
        runCurrent()
        assertEquals("Shopping\n- [ ] bread", store.get("n1")!!.content, "still typing: not written yet")

        advanceTimeBy(400)
        runCurrent()
        val n = store.get("n1")!!
        assertEquals("Shopping list\n- [ ] bread\n- [ ] milk", n.content)
        assertEquals("Shopping list", n.title)
        assertTrue(n.dirty)
        assertEquals(1L, n.rev)
        assertEquals(500L, n.modified)
        assertEquals(SaveState.PENDING, vm.state.value.save)
        assertEquals(1, changes)

        // the sync marks it clean → "Synced"
        store.update("n1") { it.copy(dirty = false) }
        runCurrent()
        assertEquals(SaveState.SYNCED, vm.state.value.save)
    }

    @Test fun aServerChangeShowsUpOnlyWhenNothingIsUnsaved() = runTest(dispatcher) {
        synced("n1", "A\nv1")
        val vm = editor("n1")
        runCurrent()
        store.update("n1") { it.copy(content = "A\nfrom the server") }
        runCurrent()
        assertEquals("A\nfrom the server", vm.state.value.text)

        vm.onText("A\ntyping…")
        store.update("n1") { it.copy(content = "A\nanother server change") }
        runCurrent()
        assertEquals("A\ntyping…", vm.state.value.text, "a sync never overwrites what is being typed")
    }

    @Test fun conflictCopyKeepsItsTitleUntilResolved() = runTest(dispatcher) {
        store.insert(LocalNote("c", title = "Plan (conflict 8 Oct 14:02)", content = "Plan\nmine", modified = 1, conflict = true))
        val vm = editor("c")
        runCurrent()
        vm.onText("Plan\nmine, edited")
        advanceUntilIdle()
        assertEquals("Plan (conflict 8 Oct 14:02)", store.get("c")!!.title)
        vm.resolveConflict()
        advanceUntilIdle()
        assertFalse(store.get("c")!!.conflict)
        assertEquals("Plan", store.get("c")!!.title)
    }

    @Test fun checklistToggleEditsTheText() = runTest(dispatcher) {
        synced("n1", "Todo\n- [ ] a\n- [x] b")
        val vm = editor("n1")
        runCurrent()
        vm.toggleCheck(1)
        vm.toggleCheck(2)
        advanceUntilIdle()
        assertEquals("Todo\n- [x] a\n- [ ] b", store.get("n1")!!.content)
    }

    @Test fun deleteMakesATombstoneOrDropsANeverSyncedNote() = runTest(dispatcher) {
        synced("s", "synced")
        store.insert(LocalNote("l", title = "local", content = "local", modified = 1, dirty = true))
        val a = editor("s")
        val b = editor("l")
        runCurrent()
        a.delete()
        b.delete()
        advanceUntilIdle()
        val t = store.get("s")!!
        assertTrue(t.deleted && t.dirty)
        assertNull(store.get("l"))
        assertTrue(a.state.value.gone)
    }

    @Test fun closingAnEmptyNewNoteDiscardsIt() = runTest(dispatcher) {
        val list = NotesListViewModel(store, { changes++ }, { 7L }) { "new-${++ids}" }
        val id = list.newNote()
        assertEquals(0, changes, "an empty note is not synced")
        val vm = editor(id)
        runCurrent()
        vm.close()
        advanceUntilIdle()
        assertNull(store.get(id))
    }

    @Test fun listSearchFoldersAndSharedText() = runTest(dispatcher) {
        synced("a", "Trip to Lisbon\nflights in May", category = "Travel")
        synced("b", "Groceries\nbread, milk", category = "Home")
        synced("c", "Roadmap\nnew app", category = "Work/Projects")
        val list = NotesListViewModel(store, { changes++ }, { 7L }) { "new-${++ids}" }
        advanceUntilIdle()
        assertEquals(3, list.state.value.notes.size)
        assertEquals(listOf("Home", "Travel", "Work", "Work/Projects"), list.state.value.folders.map { it.path })

        list.search("lisb")
        advanceUntilIdle()
        assertEquals(listOf("a"), list.state.value.notes.map { it.localId })
        list.search("")
        list.showFolder("Work")
        advanceUntilIdle()
        assertEquals(listOf("c"), list.state.value.notes.map { it.localId })

        // shared text: a new note in the folder on screen, synced soon
        val id = list.newNote("# Article\n\nhttps://example.org")
        advanceUntilIdle()
        val n = store.get(id)!!
        assertEquals("Article", n.title)
        assertEquals("Work", n.category)
        assertTrue(n.dirty)
        assertEquals(1, changes)
    }

    @Test fun typingIntoTheSearchBoxIsNeverOverwrittenByAStaleQuery() = runTest(dispatcher) {
        synced("b", "Groceries\nbread, milk")
        val list = NotesListViewModel(store, { changes++ }, { 7L }) { "new-${++ids}" }
        advanceUntilIdle()
        for (typed in listOf("g", "gr", "gro")) {
            list.search(typed)
            advanceTimeBy(100)
            assertEquals(typed, list.state.value.query.text, "right after the key")
        }
        advanceUntilIdle()
        assertEquals("gro", list.state.value.query.text)
        // a store change (a sync, an autosave) re-runs the debounced query, which is now older than the field
        list.search("groc")
        synced("c", "Gro-something")
        advanceTimeBy(50)
        assertEquals("groc", list.state.value.query.text, "a store change must not put the old text back")
        advanceUntilIdle()
        assertEquals("groc", list.state.value.query.text)
        assertEquals(listOf("b"), list.state.value.notes.map { it.localId })
    }
}
