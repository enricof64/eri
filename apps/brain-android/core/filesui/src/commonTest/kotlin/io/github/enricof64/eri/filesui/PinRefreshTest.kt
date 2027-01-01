// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.Pin
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class PinRefreshTest {
    private class Host(val fail: Boolean = false) : LocalFileHost by NoLocalFiles {
        val fetched = ArrayList<String>()
        override suspend fun fetch(backend: FilesBackend, space: String, item: FileItem, onProgress: (Float) -> Unit): String {
            if (fail) throw FilesError.Unreachable("offline")
            fetched += item.etag; return "h"
        }
    }

    private val backend = FakeBackend()
    private val changed = Entry(FileItem(id = "i1", name = "a.pdf", size = 20, etag = "2-bb"), "docs/a.pdf")

    @Test fun aChangedPinGetsTheNewCopyAndThePinMovesOn() = runTest {
        val pins = MemoryPinStore().also { it.put(Pin("alice", "i1", "a.pdf", "1-aa", 10, 0)) }
        val host = Host()
        assertEquals(1, refreshPinnedCopies(pins, host, backend, "alice", listOf(changed)) { 5 })
        assertEquals(listOf("2-bb"), host.fetched)
        assertEquals(Pin("alice", "i1", "docs/a.pdf", "2-bb", 20, 0), pins.all().single())
    }

    @Test fun aFailedDownloadLeavesThePinForTheNextTry() = runTest {
        val old = Pin("alice", "i1", "a.pdf", "1-aa", 10, 0)
        val pins = MemoryPinStore().also { it.put(old) }
        assertEquals(0, refreshPinnedCopies(pins, Host(fail = true), backend, "alice", listOf(changed)) { 5 })
        assertEquals(old, pins.all().single())
    }

    @Test fun aHostWithoutLocalFilesDoesNothing() = runTest {
        val pins = MemoryPinStore().also { it.put(Pin("alice", "i1", "a.pdf", "1-aa", 10, 0)) }
        assertEquals(0, refreshPinnedCopies(pins, NoLocalFiles, backend, "alice", listOf(changed)) { 5 })
    }

    @Test fun anyFailureBecomesATypedError() {
        val e = IllegalStateException("disk full").toFilesError()
        assertEquals("local_copy", e.code)
        assertEquals("error.files.local_copy", e.i18nKey)
        val typed = FilesError.Quota(1, 2, 3)
        assertTrue(typed.toFilesError() === typed)
        var out: FilesError? = null
        out = handOff { throw FilesError.NoApp("none") }
        assertEquals("no_app", out?.code)
        assertEquals(null, handOff { })
    }
}
