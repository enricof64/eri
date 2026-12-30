// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.filesui.scan.ScanNames
import io.github.enricof64.eri.filesui.scan.ScanSizing
import io.github.enricof64.eri.shared.share.ShareInbox
import io.github.enricof64.eri.shared.share.ShareManifest
import io.github.enricof64.eri.shared.share.ShareManifestFile
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class IncomingSharesTest {
    private fun files(m: ShareManifest) = SharedToFiles.plan(m).filterIsInstance<SharedItem.FileCopy>()
    private fun links(m: ShareManifest) = SharedToFiles.plan(m).filterIsInstance<SharedItem.Link>()

    @Test fun filesKeepTheirNameAndSize() {
        val m = ShareManifest(app = "files", files = listOf(ShareManifestFile("ab12-Report.pdf", "Report.pdf", "application/pdf", 1234)))
        val f = files(m).single()
        assertEquals("ab12-Report.pdf", f.file); assertEquals("Report.pdf", f.name); assertEquals(1234L, f.size)
    }

    @Test fun aFileNameThatEscapesTheShareFolderIsDropped() {
        val m = ShareManifest(files = listOf(
            ShareManifestFile("../secret"), ShareManifestFile("a/b.txt"), ShareManifestFile(".hidden"), ShareManifestFile(""), ShareManifestFile("ok.txt", "ok.txt"),
        ))
        assertEquals(listOf("ok.txt"), files(m).map { it.file })
    }

    @Test fun theShownNameIsMadeSafe() {
        assertEquals("evil.txt", SharedToFiles.cleanName("../../evil.txt"))
        assertEquals("a b", SharedToFiles.cleanName("a\u0001 b"))
        assertEquals("file", SharedToFiles.cleanName(" .. "))
        assertEquals(120, SharedToFiles.cleanName("x".repeat(500)).length)
    }

    @Test fun aSharedLinkBecomesAnInternetShortcut() {
        val m = ShareManifest(text = "https://www.example.org/a/b?x=1", subject = "Garden notes")
        val l = links(m).single()
        assertEquals("Garden notes.url", l.name)
        assertEquals("[InternetShortcut]\r\nURL=https://www.example.org/a/b?x=1\r\n", l.bytes.decodeToString())
    }

    @Test fun aLinkWithoutATitleIsNamedAfterItsHost() {
        assertEquals("example.org.url", SharedToFiles.linkName("https://www.example.org:8443/x", null))
        assertEquals("example.org.url", SharedToFiles.linkName("http://user@example.org/x", "  "))
        assertEquals("Luna Nova.url", SharedToFiles.linkName("https://example.org", "Luna/Nova:"))
    }

    @Test fun onlyWebLinksAreKept() {
        assertEquals(listOf("https://example.org/1", "http://example.org/2"), SharedToFiles.webUrls("https://example.org/1\nhello world\nhttp://example.org/2\nhttps://example.org/1\nftp://example.org/x\nhttps://"))
        assertFalse(SharedToFiles.isWebUrl("https://a b"))
        assertFalse(SharedToFiles.isWebUrl("javascript:alert(1)"))
        assertTrue(SharedToFiles.isWebUrl("HTTPS://Example.org"))
    }

    @Test fun twoLinksDoNotShareOneTitle() {
        val m = ShareManifest(text = "https://example.org/1\nhttps://example.net/2", subject = "Both")
        assertEquals(listOf("example.org.url", "example.net.url"), links(m).map { it.name })
    }

    @Test fun aDamagedManifestIsBounded() {
        val m = ShareManifest(files = (1..200).map { ShareManifestFile("f$it.txt") })
        assertEquals(SharedToFiles.MAX_ITEMS, SharedToFiles.plan(m).size)
    }

    @Test fun theFilesInboxHasItsOwnFolderName() {
        assertEquals("files", ShareInbox.APP_FILES)
        assertTrue(ShareInbox.parse(ShareInbox.encode(ShareManifest(app = ShareInbox.APP_FILES, files = listOf(ShareManifestFile("a.pdf")))))!!.app == "files")
    }

    @Test fun scanDefaultNameIsPaddedLikeAndroid() {
        assertEquals("Scan 2026-12-30 09-05", ScanNames.defaultName("Scan", 2026, 12, 30, 9, 5))
        assertEquals("Scansione 0999-01-02 00-00", ScanNames.defaultName("Scansione", 999, 1, 2, 0, 0))
    }

    @Test fun pagesAreScaledDownNeverUp() {
        assertEquals(1654 to 1169, ScanSizing.fit(3308, 2338, 1654))
        assertEquals(1169 to 1654, ScanSizing.fit(2338, 3308, 1654))
        assertEquals(800 to 600, ScanSizing.fit(800, 600, 1654))
        assertEquals(1 to 1, ScanSizing.fit(0, 5, 100))
        assertEquals(100 to 1, ScanSizing.fit(10000, 3, 100))
    }
}
