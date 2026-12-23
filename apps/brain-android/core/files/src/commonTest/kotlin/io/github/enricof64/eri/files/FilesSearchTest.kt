// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** The search logic with no screen: folding, the phone's own index built from cached folders, and what each situation shows. */
class FilesSearchTest {
    private fun e(id: String, name: String, path: String, space: String = "alice", dir: Boolean = false) =
        Entry(FileItem(id = id, name = name, isDir = dir, path = path, space = space), path)

    private val tree = listOf(
        e("1", "Taxes", "Taxes", dir = true),
        e("2", "declaration.pdf", "Taxes/2026/declaration.pdf"),
        e("3", "Café menu.txt", "Notes/Café menu.txt"),
        e("4", "menu-2027.txt", "Notes/menu-2027.txt"),
        e("5", "policy-home.pdf", "Insurance/policy-home.pdf", space = "family"),
    )

    @Test fun foldIgnoresCaseAndAccents() {
        assertEquals("cafe menu", SearchFold.fold("CAFÉ Menu"))
        assertEquals(listOf("resume", "2026"), SearchFold.tokens("  Résumé   2026 "))
    }

    @Test fun nameAndPathAreSearchedAndRanked() {
        val ix = LocalSearchIndex(tree)
        assertEquals(listOf("2"), ix.search("declaration").map { it.item.id })
        assertEquals(listOf("3"), ix.search("cafe menu").map { it.item.id })
        assertEquals(setOf("3", "4"), ix.search("menu").map { it.item.id }.toSet())
        // a word of the PATH finds the file (the folder it sits in)
        assertEquals(setOf("2"), ix.search("taxes 2026").map { it.item.id }.toSet())
        // the name that starts with the query comes before one that only contains it
        assertEquals("4", ix.search("menu-").first().item.id)
        assertTrue(ix.search("zzz").isEmpty()); assertTrue(ix.search("   ").isEmpty())
        assertEquals(listOf("5"), ix.search("policy", space = "family").map { it.item.id })
        assertTrue(ix.search("policy", space = "alice").isEmpty())
        assertEquals(1, ix.search("menu", limit = 1).size)
    }

    @Test fun theIndexIsBuiltFromCachedFoldersOfThisOwnerOnly() = runTest {
        val cache = MemoryFilesCache(); val fake = FakeBackend()
        val alice = FilesRepository(fake, "alice", cache, now = { 5 }); val bob = FilesRepository(fake, "bob", cache, now = { 5 })
        assertEquals(0, alice.localIndex().size)
        val root = (alice.folder("alice", null, "") as FilesLoad.Ready).data
        val taxes = root.entries.first { it.item.name == "Taxes" }
        alice.folder("alice", taxes.item.id, taxes.path)
        val ix = alice.localIndex()
        assertTrue(ix.size >= 2)
        val hit = ix.search("2026").single()
        assertEquals("Taxes/2026", hit.path); assertEquals("alice", hit.item.space)
        assertEquals(0, bob.localIndex().size, "another owner never sees these entries")
    }

    @Test fun anOwnerNameWithLikeCharactersStillMatchesExactly() = runTest {
        val cache = MemoryFilesCache(); val fake = FakeBackend()
        FilesRepository(fake, "a_b", cache, now = { 1 }).folder("alice", null, "")
        assertEquals(0, FilesRepository(fake, "axb", cache, now = { 1 }).localIndex().size)
        assertTrue(FilesRepository(fake, "a_b", cache, now = { 1 }).localIndex().size > 0)
    }

    @Test fun anEntryCachedWithoutAPathIsSkippedNotInvented() {
        val cache = MemoryFilesCache()
        cache.put("o|native|folder|s||", CachedEntry(FilesJson.encodeToString(FolderPage.serializer(), FolderPage(items = listOf(FileItem("1", "old.txt")))), 1))
        assertEquals(0, FilesRepository(FakeBackend(), "o", cache, now = { 1 }).localIndex().size)
    }

    private val local = listOf(tree[3])
    private val remoteOk = FilesLoad.Ready(listOf(tree[1]))

    @Test fun reducerStates() {
        assertEquals(SearchState.Idle(7), SearchReducer.reduce("", local, null, 7))
        assertEquals(SearchState.Searching(local), SearchReducer.reduce("menu", local, null, 7))
        val live = assertIs<SearchState.Results>(SearchReducer.reduce("menu", local, remoteOk, 7))
        assertEquals(SearchSource.SERVER, live.source); assertEquals(listOf("2", "4"), live.items.map { it.item.id })
        val saved = assertIs<SearchState.Results>(SearchReducer.reduce("menu", emptyList(), FilesLoad.Ready(listOf(tree[1]), FilesOffline(1, 60_000)), 7))
        assertEquals(SearchSource.SAVED_ANSWER, saved.source); assertEquals(60_000, saved.offline?.ageMs)
        assertEquals(SearchState.Empty(online = true), SearchReducer.reduce("zzz", emptyList(), FilesLoad.Ready(emptyList()), 7))
        assertEquals(SearchState.Empty(online = false), SearchReducer.reduce("zzz", emptyList(), FilesLoad.Failed(FilesError.Unreachable("down")), 7))
    }

    @Test fun offlineFallsBackToThePhoneButASignInProblemIsNeverHidden() {
        val down = FilesLoad.Failed(FilesError.Unreachable("down"))
        val r = assertIs<SearchState.Results>(SearchReducer.reduce("menu", local, down, 7))
        assertEquals(SearchSource.THIS_PHONE, r.source); assertEquals(local, r.items)
        val auth = FilesLoad.Failed(FilesError.Unauthorized("expired"))
        assertIs<SearchState.Failed>(SearchReducer.reduce("menu", local, auth, 7))
    }

    @Test fun mergeKeepsTheServerOrderWithoutRepeats() {
        assertEquals(listOf("2", "4", "3"), SearchReducer.merge(listOf(tree[1], tree[3]), listOf(tree[3], tree[2])).map { it.item.id })
    }

    @Test fun askStates() {
        assertEquals(AskState.NothingFound, AskState.of(SemanticAnswer("", emptyList())))
        assertIs<AskState.Answer>(AskState.of(SemanticAnswer("yes", emptyList())))
        assertEquals(AskState.Offline, AskState.of(FilesError.Unreachable("down")))
        assertIs<AskState.Failed>(AskState.of(FilesError.Unauthorized("expired")))
    }

    @Test fun askIsHiddenWithoutTheCapabilityAndShownWithIt() = runTest {
        assertTrue(!FilesGate.allowed(FilesAction.ASK, Capabilities.NATIVE, SpaceRole.READ), "the native server has no semantic route")
        val withAsk = Capabilities(Capabilities.NATIVE.supported + Capability.SEMANTIC_SEARCH)
        assertTrue(FilesGate.allowed(FilesAction.ASK, withAsk, SpaceRole.READ))
        // the safety net: a backend without it fails before reaching the server
        val gated = GatedBackend(FakeBackend())
        val err = runCatching { gated.ask("x") }.exceptionOrNull()
        assertIs<FilesError.CapabilityMissing>(err)
        assertEquals("Found 1 file(s) that match.", GatedBackend(FakeBackend(withAsk)).ask("declaration").text)
    }
}
