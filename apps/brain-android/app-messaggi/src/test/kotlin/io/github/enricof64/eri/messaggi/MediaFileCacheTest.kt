// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.ktor.client.HttpClient
import java.io.File
import java.nio.file.Files
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/**
 * [MediaFileCache.cachedFileFor] — the local-only, never-touches-the-network lookup
 * [io.github.enricof64.eri.messaggi.ui.FileBubble]'s PDF preview relies on to decide whether a
 * thumbnail can be rendered for free (see that function's own doc, and [MediaFileCache]'s own doc
 * on [MediaFileCache.cachedFileFor] for the "why" — a `PdfRenderer` thumbnail needs the WHOLE file,
 * so this must be checked before ever deciding a real download is worth paying for). [MatrixApi]/
 * [MatrixSession] are never actually hit by this method (no network/account lookups happen), but
 * are real instances rather than mocks — [MediaFileCache] has no seam to substitute them, and
 * both are plain Kotlin (no Android framework dependency) so constructing them here is safe
 * without Robolectric, same as this module's `ConversationScreen` previews already do.
 */
class MediaFileCacheTest {
    private lateinit var cacheDir: File
    private lateinit var cache: MediaFileCache

    @BeforeTest
    fun setUp() {
        cacheDir = Files.createTempDirectory("media-file-cache-test").toFile()
        val session = MatrixSession(InMemoryKeyValueStorage(), InMemorySecretStorage())
        cache = MediaFileCache(MatrixApi(HttpClient()), session, cacheDir)
    }

    @AfterTest
    fun tearDown() {
        cacheDir.deleteRecursively()
    }

    @Test fun malformedUrlIsNull() {
        assertNull(cache.cachedFileFor("not-an-mxc-url"))
    }

    @Test fun neverDownloadedIsNull() {
        // A well-formed `mxc://` url, but nothing was ever written to [cacheDir] for it — this is
        // the ordinary "scrolled past, never tapped" case a PDF file bubble starts in.
        assertNull(cache.cachedFileFor("mxc://example.org/abc123"))
    }

    @Test fun alreadyDownloadedReturnsTheSameFileFileForWouldHaveReturned() {
        val expected = File(cacheDir, "msg-example.org-abc123")
        expected.writeText("%PDF-1.4 fake bytes")
        assertEquals(expected, cache.cachedFileFor("mxc://example.org/abc123"))
    }

    @Test fun aZeroByteStubDoesNotCountAsDownloaded() {
        // [MediaFileCache.fileFor] deletes its destination file on a failed download, but a crash
        // between creating and writing to it could in principle leave an empty stub behind — this
        // must read as "not downloaded", not as a corrupt zero-byte preview.
        File(cacheDir, "msg-example.org-abc123").createNewFile()
        assertNull(cache.cachedFileFor("mxc://example.org/abc123"))
    }

    // A truncated download must never be mistaken for the file (SPEC §196): a PDF «impossible to open».
    @Test fun aFileSmallerThanTheDeclaredSizeIsNotUsable() {
        val f = File(cacheDir, "msg-example.org-abc123")
        f.writeBytes(ByteArray(1_000))
        assertNull(cache.cachedFileFor("mxc://example.org/abc123", expectedSize = 5_000L))
        assertEquals(f, cache.cachedFileFor("mxc://example.org/abc123", expectedSize = 1_000L))
        // a bridge may re-encode: a larger file, or an unknown/zero size, is accepted as before
        assertEquals(f, cache.cachedFileFor("mxc://example.org/abc123", expectedSize = 400L))
        assertEquals(f, cache.cachedFileFor("mxc://example.org/abc123", expectedSize = null))
        assertEquals(f, cache.cachedFileFor("mxc://example.org/abc123", expectedSize = 0L))
    }
}
