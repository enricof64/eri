// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FilesError
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertSame
import kotlin.test.assertTrue
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.withLock

class LocalCopyTest {
    private fun tmp(): File = Files.createTempDirectory("eri-localcopy").toFile().also { it.deleteOnExit() }

    @Test fun aFinishedPartBecomesTheCopy() {
        val d = tmp()
        val part = File(d, "a.part").also { it.writeBytes(ByteArray(10) { 1 }) }
        val out = File(d, "a")
        finishLocalCopy(part, out, 10)
        assertTrue(out.isFile && out.length() == 10L)
        assertFalse(part.exists())
    }

    @Test fun aCopyAlreadyThereWithTheRightSizeIsEnoughWhenThePartIsGone() {
        val d = tmp()
        val out = File(d, "a").also { it.writeBytes(ByteArray(10)) }
        finishLocalCopy(File(d, "a.part"), out, 10)
        assertEquals(10L, out.length())
    }

    @Test fun aRenameThatFailsFallsBackToACopyOrToAnError() {
        val d = tmp()
        // the destination is a non-empty folder: delete and rename both fail, and so does the copy
        val out = File(d, "a").also { it.mkdirs(); File(it, "x").writeText("x") }
        val part = File(d, "a.part").also { it.writeBytes(ByteArray(10)) }
        assertFailsWith<FilesError> { finishLocalCopy(part, out, 10) }
    }

    @Test fun twoCallersOnTheSameDestinationTakeTurns() = runBlocking {
        val gate = LocalCopyGate()
        assertSame(gate.lockFor("x"), gate.lockFor("x"))
        val order = ArrayList<String>()
        val release = CompletableDeferred<Unit>()
        coroutineScope {
            val first = async { gate.lockFor("x").withLock { order += "first-in"; release.await(); order += "first-out" } }
            while (order.isEmpty()) kotlinx.coroutines.yield()
            val second = async { gate.lockFor("x").withLock { order += "second" } }
            repeat(20) { kotlinx.coroutines.yield() }
            assertEquals(listOf("first-in"), order, "the second waits for the first")
            release.complete(Unit)
            first.await(); second.await()
        }
        assertEquals(listOf("first-in", "first-out", "second"), order)
    }
}
