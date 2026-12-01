// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.coroutines.runBlocking
import java.time.LocalDate

/**
 * The Task section of Altro (SPEC 605) on invented tasks. Before the move the screen was Android's own list (no store: its view model
 * took these tasks through `preview`); after it, it is ERI Task's screen over a store, which [install] fills: the same tasks.
 */
object TasksParity {
    private val today = LocalDate.now()
    private fun d(plus: Long) = today.plusDays(plus).toString()

    fun install(app: AppContainer) {
        app.tasks.previewProfile = "sample"
        app.tasks.storeFor = { store() }
    }

    private fun store(): InMemoryTaskStore = InMemoryTaskStore().also { s ->
        runBlocking {
            s.setLists(listOf(LocalList("inbox", "Inbox")))
            s.setMeta(SyncEngine.META_DEFAULT_LIST, "inbox")
            var n = 0
            suspend fun put(f: TaskFields) { n++; s.insert(LocalTask(localId = "l$n", listId = "inbox", uid = "u$n", fields = f, rev = 1, modified = 1L)) }
            put(TaskFields("Send the invoice", due = d(-1), priority = 3))
            put(TaskFields("Water the plants", due = d(0)))
            put(TaskFields("Book the dentist", notes = "Ask for the first week of March", due = d(3), priority = 2))
            put(TaskFields("Read the contract"))
            put(TaskFields("Order tea", done = true, completedAt = d(-2), due = d(-2)))
        }
    }
}
