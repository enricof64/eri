// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.smb

import io.github.enricof64.eri.archive.app.BrowseProblem
import io.github.enricof64.eri.archive.app.BrowseRules
import io.github.enricof64.eri.archive.app.Listing
import io.github.enricof64.eri.archive.app.SortBy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A fake share with invented names: no network, no library. */
private class FakeShare(private val tree: Map<String, List<SmbEntryInfo>>, private val failWith: SmbFailure? = null) : SmbShare {
    val asked = mutableListOf<String>()
    override fun list(path: String): List<SmbEntryInfo> {
        asked += path
        failWith?.let { throw it }
        return tree[path] ?: throw SmbFailure(SmbFailure.Kind.NOT_FOUND)
    }
}

class SmbSourceTest {
    private val tree = mapOf(
        "" to listOf(
            SmbEntryInfo("Photos", true, 0, 5, false),
            SmbEntryInfo("notes.txt", false, 12, 9, false),
            SmbEntryInfo(".trash", true, 0, 1, false),
            SmbEntryInfo("desktop.ini", false, 3, 1, hiddenAttribute = true),
            SmbEntryInfo(".", true, 0, 0, false),
            SmbEntryInfo("..", true, 0, 0, false),
        ),
        "Photos" to listOf(SmbEntryInfo("trip-1.jpg", false, 2048, 7, false)),
    )

    @Test fun theFlagIsDarkByDefault() {
        assertFalse(SmbFeature.enabled)
    }

    @Test fun listsARootAndASubfolderWithPathsRelativeToTheShare() {
        val src = SmbSource(FakeShare(tree))
        val root = assertIs<Listing.Ok>(src.list("")).entries
        assertEquals(listOf("Photos", "notes.txt", ".trash", "desktop.ini"), root.map { it.name }, "dot entries never reach the screen")
        assertEquals("Photos", root.first().path)
        val sub = assertIs<Listing.Ok>(src.list("Photos")).entries
        assertEquals("Photos/trip-1.jpg", sub.single().path)
        assertEquals(2048, sub.single().size)
        assertEquals(0, root.first().size, "a folder has no size")
    }

    @Test fun hiddenIsADotNameOrTheServersHiddenAttributeAndTheSharedRulesHideIt() {
        val src = SmbSource(FakeShare(tree))
        val rows = assertIs<Listing.Ok>(src.list("")).entries
        assertEquals(listOf(".trash", "desktop.ini"), rows.filter { it.hidden }.map { it.name })
        assertEquals(listOf("Photos", "notes.txt"), BrowseRules.arrange(rows, SortBy.NAME, showHidden = false).map { it.name })
    }

    @Test fun aPathThatClimbsOutIsRefusedWithoutAskingTheLibrary() {
        val share = FakeShare(tree)
        for (p in listOf("..", "Photos/../..", "/abs", "a//b", "a\\b", "a/./b")) {
            assertEquals(Listing.Failed(BrowseProblem.OUTSIDE), SmbSource(share).list(p), p)
        }
        assertTrue(share.asked.isEmpty())
    }

    @Test fun everyFailureOfTheLibraryBecomesAProblemTheScreenCanSay() {
        val want = mapOf(
            SmbFailure.Kind.NOT_FOUND to BrowseProblem.NOT_FOUND,
            SmbFailure.Kind.NOT_A_FOLDER to BrowseProblem.NOT_A_FOLDER,
            SmbFailure.Kind.DENIED to BrowseProblem.DENIED,
            SmbFailure.Kind.UNREACHABLE to BrowseProblem.UNREACHABLE,
        )
        for ((k, p) in want) assertEquals(Listing.Failed(p), SmbSource(FakeShare(tree, SmbFailure(k))).list(""), k.name)
        assertEquals(Listing.Failed(BrowseProblem.NOT_FOUND), SmbSource(FakeShare(tree)).list("Nothing"))
    }

    @Test fun smb1IsRefusedWhateverTheLibraryOffers() {
        val ok = SmbPlace("files.example.test", "family", "alice")
        assertNull(SmbConfig.check(ok))
        assertEquals(SmbConfigProblem.SMB1_REFUSED, SmbConfig.check(ok.copy(minDialect = SmbDialect.SMB1)))
        assertNull(SmbConfig.check(ok.copy(minDialect = SmbDialect.SMB_2_0_2)))
        assertNull(SmbConfig.check(ok.copy(minDialect = SmbDialect.SMB_3_1_1, requireEncryption = true)))
    }

    @Test fun hostShareAndUserAreChecked() {
        val ok = SmbPlace("192.0.2.10", "family", "alice")
        assertNull(SmbConfig.check(ok))
        assertNull(SmbConfig.check(ok.copy(host = "nas-1.example.test")))
        for (h in listOf("", "smb://nas", "nas/share", "nas\\share", "-nas", ".nas", "nas with space", "nas:445/x?")) {
            assertEquals(SmbConfigProblem.BAD_HOST, SmbConfig.check(ok.copy(host = h)), h)
        }
        assertEquals(SmbConfigProblem.ADMIN_SHARE, SmbConfig.check(ok.copy(share = "C$")))
        assertEquals(SmbConfigProblem.ADMIN_SHARE, SmbConfig.check(ok.copy(share = "IPC$")))
        for (s in listOf("", "..", "a/b", "a\\b", "a*b")) assertEquals(SmbConfigProblem.BAD_SHARE, SmbConfig.check(ok.copy(share = s)), s)
        for (u in listOf("", "  ", "a/b", "a\\b", "a\nb")) assertEquals(SmbConfigProblem.NO_USER, SmbConfig.check(ok.copy(user = u)), u)
    }
}
