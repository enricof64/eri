// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.smb

import io.github.enricof64.eri.archive.app.Listing
import io.github.enricof64.eri.archive.remote.RemoteFailure
import kotlinx.coroutines.test.runTest
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.io.OutputStream
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** An in-memory share with invented names: no network, no library. */
private class MemShare : SmbShareRw {
    val files = linkedMapOf<String, ByteArray>("Docs/a.txt" to byteArrayOf(1, 2, 3))
    val folders = mutableSetOf("Docs")
    val calls = mutableListOf<String>()
    override fun list(path: String): List<SmbEntryInfo> {
        calls += "list:$path"
        if (path != "" && path !in folders) throw SmbFailure(SmbFailure.Kind.NOT_FOUND)
        val kids = files.keys.filter { it.substringBeforeLast('/', "") == path }.map { SmbEntryInfo(it.substringAfterLast('/'), false, files.getValue(it).size.toLong(), 0, false) }
        val dirs = folders.filter { it.substringBeforeLast('/', "") == path && it.isNotEmpty() }.map { SmbEntryInfo(it.substringAfterLast('/'), true, 0, 0, false) }
        return dirs + kids
    }
    override fun read(path: String, out: OutputStream, onProgress: (Long) -> Unit) {
        val b = files[path] ?: throw SmbFailure(SmbFailure.Kind.NOT_FOUND)
        out.write(b); onProgress(b.size.toLong())
    }
    override fun write(path: String, input: InputStream, onProgress: (Long) -> Unit) {
        if (path in files) throw SmbFailure(SmbFailure.Kind.EXISTS)
        val b = input.readBytes(); files[path] = b; onProgress(b.size.toLong())
    }
    override fun mkdir(path: String) { if (path in folders) throw SmbFailure(SmbFailure.Kind.EXISTS); folders += path }
    override fun delete(path: String) { calls += "delete:$path"; if (files.remove(path) == null && !folders.remove(path)) throw SmbFailure(SmbFailure.Kind.NOT_FOUND) }
    override fun rename(from: String, to: String) {
        if (to in files) throw SmbFailure(SmbFailure.Kind.EXISTS)
        files[to] = files.remove(from) ?: throw SmbFailure(SmbFailure.Kind.NOT_FOUND)
    }
}

class SmbRemoteTest {
    private val share = MemShare()
    private val remote = SmbRemote(share)

    @Test fun listsThroughTheSameSourceAsTheSpike() = runTest {
        val l = assertIs<Listing.Ok>(remote.list(""))
        assertEquals(listOf("Docs"), l.entries.map { it.name })
    }

    @Test fun downloadWritesTheBytesAndAShortSizeIsAnError() = runTest {
        val out = ByteArrayOutputStream()
        remote.download("Docs/a.txt", 3, out) {}
        assertEquals(3, out.size())
        assertEquals(RemoteFailure.Kind.BAD_ANSWER, assertFailsWith<RemoteFailure> { remote.download("Docs/a.txt", 9, ByteArrayOutputStream()) {} }.kind)
    }

    @Test fun uploadNeverReplaces() = runTest {
        remote.upload("Docs/b.txt", 2, ByteArrayInputStream(byteArrayOf(9, 9))) {}
        assertTrue("Docs/b.txt" in share.files)
        assertEquals(RemoteFailure.Kind.EXISTS, assertFailsWith<RemoteFailure> { remote.upload("Docs/a.txt", 1, ByteArrayInputStream(byteArrayOf(1))) {} }.kind)
        assertEquals(byteArrayOf(1, 2, 3).toList(), share.files.getValue("Docs/a.txt").toList())
    }

    @Test fun renameAndMkdirRefuseATakenName() = runTest {
        remote.upload("Docs/c.txt", 1, ByteArrayInputStream(byteArrayOf(5))) {}
        assertEquals(RemoteFailure.Kind.EXISTS, assertFailsWith<RemoteFailure> { remote.rename("Docs/c.txt", "Docs/a.txt") }.kind)
        assertEquals(RemoteFailure.Kind.EXISTS, assertFailsWith<RemoteFailure> { remote.mkdir("Docs") }.kind)
        remote.rename("Docs/c.txt", "Docs/d.txt")
        assertTrue("Docs/d.txt" in share.files)
    }

    @Test fun aPathThatClimbsOutNeverReachesTheLibrary() = runTest {
        assertFailsWith<RemoteFailure> { remote.delete("../x") }
        assertFailsWith<RemoteFailure> { remote.delete("") }
        assertFailsWith<RemoteFailure> { remote.rename("Docs/a.txt", "../x") }
        assertTrue(share.calls.none { it.startsWith("delete:") })
    }

    @Test fun libraryFailuresBecomeTheAppsKinds() = runTest {
        assertEquals(RemoteFailure.Kind.NOT_FOUND, assertFailsWith<RemoteFailure> { remote.delete("Docs/missing.txt") }.kind)
    }
}
