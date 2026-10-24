package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.eri.EriBackend
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.eri.NoteEri
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.notes.NoteEriAnswer
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NoteEriTest {
    private class Fake : EriBackend {
        val asked = mutableListOf<String>()
        val tasks = mutableListOf<Pair<String, String>>()
        val memories = mutableListOf<String>()
        var failNetwork = false
        var failTaskAfter = Int.MAX_VALUE
        override suspend fun ask(action: String, title: String, content: String): NoteEriAnswer {
            asked += action
            if (failNetwork) throw BrainApiException(0, "network", "unreachable")
            return when (action) {
                "brief" -> NoteEriAnswer(text = " A note about $title. ")
                "summary" -> NoteEriAnswer(text = "- one\n- two")
                else -> NoteEriAnswer(tasks = listOf("Call Marco", " ", "Book train"))
            }
        }
        override suspend fun addTask(title: String, description: String) {
            if (tasks.size >= failTaskAfter) throw BrainApiException(502, "tasks.error", "store down")
            tasks += title to description
        }
        override suspend fun remember(text: String) { memories += text }
    }

    private var content = "Trip\nflights in May"
    private fun TestScope.eri(fake: Fake) = NoteEri(this, fake, { "Trip" to content }, { "From «$it»" }, { t, b -> "Note «$t»: $b" })

    @Test fun openReadsTheNoteThenSummarizes() = runTest {
        val f = Fake()
        val e = eri(f)
        e.open()
        assertTrue(e.state.value.busy)
        runCurrent()
        val s = e.state.value
        assertTrue(s.open)
        assertFalse(s.busy)
        assertEquals("A note about Trip.", s.brief)
        assertEquals(1, s.answers)
        e.summarize()
        runCurrent()
        assertEquals(EriState.Step.SUMMARY, e.state.value.step)
        assertEquals("- one\n- two", e.state.value.summary)
        assertEquals(listOf("brief", "summary"), f.asked)
    }

    @Test fun tasksPreferTheNotesOwnChecklist() = runTest {
        val f = Fake()
        content = "Trip\n- [ ] pack\n- [x] tickets\n- [ ] visa"
        val e = eri(f)
        e.proposeTasks()
        runCurrent()
        assertEquals(listOf("pack", "visa"), e.state.value.tasks)
        assertTrue(e.state.value.tasksFromChecklist)
        assertTrue(f.asked.isEmpty())
        e.toggleTask(1)
        e.createTasks()
        runCurrent()
        assertEquals(listOf("pack" to "From «Trip»"), f.tasks)
        assertEquals(EriState.Done.TasksCreated(1), e.state.value.done)
        assertEquals(listOf("visa"), e.state.value.tasks)
    }

    @Test fun tasksFromEriWhenNoChecklist() = runTest {
        val f = Fake()
        content = "Trip\nCall Marco about it"
        val e = eri(f)
        e.proposeTasks()
        runCurrent()
        assertEquals(listOf("Call Marco", "Book train"), e.state.value.tasks)
        assertFalse(e.state.value.tasksFromChecklist)
        f.failTaskAfter = 1
        e.createTasks()
        runCurrent()
        // the first one was made and is not offered again; the failure is shown
        assertEquals(listOf("Call Marco"), f.tasks.map { it.first })
        assertEquals(listOf("Book train"), e.state.value.tasks)
        assertEquals(false, e.state.value.failure?.offline)
    }

    @Test fun rememberSavesTheBriefAndOfflineIsSaid() = runTest {
        val f = Fake()
        val e = eri(f)
        e.remember()
        runCurrent()
        assertEquals(listOf("Note «Trip»: A note about Trip."), f.memories)
        assertEquals(EriState.Done.Remembered, e.state.value.done)
        f.failNetwork = true
        e.open()
        runCurrent()
        assertEquals(true, e.state.value.failure?.offline)
        e.close()
        assertFalse(e.state.value.open)
        assertNull(e.state.value.failure)
    }

    @Test fun openItems() {
        assertEquals(listOf("a", "c"), NoteEri.openItems("T\n- [ ] a\n- [x] b\n  * [ ] c\n- [ ] a\n- [ ]  "))
    }
}
