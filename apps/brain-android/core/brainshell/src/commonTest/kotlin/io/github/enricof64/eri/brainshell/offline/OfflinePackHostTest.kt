// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.offline

import io.github.enricof64.eri.brainshell.sections.SectionsBackend
import io.github.enricof64.eri.core.sync.offline.InMemoryOfflinePackStore
import io.github.enricof64.eri.core.sync.offline.OfflinePack
import io.github.enricof64.eri.core.sync.offline.PackMemories
import io.github.enricof64.eri.core.sync.offline.PackMemory
import io.github.enricof64.eri.core.sync.offline.PackSource
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Contact
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respondError
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class OfflinePackHostTest {
    private class Online : SectionsBackend {
        var failure: Exception? = null
        var memories = listOf(MemoryItem("live", memory = "Live memory"))
        override suspend fun notifications(before: Double?) = InboxPage()
        override suspend fun unread() = 0
        override suspend fun markRead(id: String) {}
        override suspend fun markAllRead() {}
        override suspend fun memories(query: String): List<MemoryItem> { failure?.let { throw it }; return memories }
        override suspend fun calendar(from: String, to: String): List<CalendarEvent> { failure?.let { throw it }; return emptyList() }
        override suspend fun contacts(query: String): List<ContactSummary> { failure?.let { throw it }; return listOf(ContactSummary("live", completeName = "Live Contact")) }
        override suspend fun journal(): List<JournalEntry> = emptyList()
    }

    private val clock = 5_000_000L
    private val store = InMemoryOfflinePackStore()
    private val profiles = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
    private val repo = BrainRepository(profiles, brainHttpClient(MockEngine { respondError(HttpStatusCode.InternalServerError) }))
    private val online = Online()

    private fun pack() = OfflinePack(
        version = 1, cursor = "c", userId = "ada",
        contacts = listOf(Contact("1", completeName = "Saved Contact")),
        memories = PackMemories(recent = listOf(PackMemory("m", "Saved memory", updatedAt = "2026-01-01"))),
        calendar = listOf(CalendarEvent(uid = "e", summary = "Saved event", start = "2026-01-05T09:00:00", end = "2026-01-05T10:00:00")),
    )

    private suspend fun host(downloaded: Boolean = true): OfflinePackHost {
        profiles.save(Profile("p1", "Ada", "https://assist.example", userId = "ada"), "sbmcp_x")
        val h = OfflinePackHost(repo, store, { clock }) { PackSource { pack() } }
        if (downloaded) h.syncFor("p1").refresh()
        return h
    }

    @Test fun serverAnswersNothingChanges() = runTest {
        val h = host()
        val b = OfflineSectionsBackend(online, h)
        assertEquals("live", b.memories("").single().id)
        assertNull(h.notice.value)
    }

    @Test fun unreachableServerServesThePackAndRaisesTheBanner() = runTest {
        val h = host()
        val b = OfflineSectionsBackend(online, h)
        online.failure = BrainApiException(0, "network", "down")
        assertEquals("m", b.memories("").single().id)
        assertEquals("Saved Contact", b.knowledgePort.contacts("", 50).single().label)
        assertEquals("Saved event", b.calendar("2026-01-04", "2026-01-11").single().summary)
        assertNotNull(h.notice.value)
        online.failure = null
        b.memories("")
        assertNull(h.notice.value, "the banner goes when the server answers again")
    }

    @Test fun rejectedTokenAndRefusalsAreNotServedFromThePack() = runTest {
        val h = host()
        val b = OfflineSectionsBackend(online, h)
        online.failure = BrainApiException(401, "invalid_token", "no")
        assertFailsWith<BrainApiException> { b.memories("") }
        online.failure = BrainApiException(404, "http_404", "no")
        assertFailsWith<BrainApiException> { b.memories("") }
        assertNull(h.notice.value)
    }

    @Test fun nothingDownloadedKeepsTheOriginalError() = runTest {
        val h = host(downloaded = false)
        online.failure = BrainApiException(0, "network", "down")
        assertFailsWith<BrainApiException> { OfflineSectionsBackend(online, h).memories("") }
        assertNull(h.notice.value)
    }

    @Test fun serverErrorsFallBackToo() = runTest {
        val h = host()
        online.failure = BrainApiException(503, "http_503", "busy")
        assertEquals("m", OfflineSectionsBackend(online, h).memories("saved").single().id)
    }

    @Test fun signOutWipesThePackBeforeTheAppsOwnCleanup() = runTest {
        val h = host()
        val order = mutableListOf<String>()
        val inner = object : LogoutHooks {
            override suspend fun unsynced(profile: Profile) = 0
            override suspend fun syncNow(profile: Profile) = 0
            override val canKeepLocal = true
            override suspend fun cleanup(profile: Profile, keepLocal: Boolean) { order += "inner:" + (store.load("p1") == null) }
        }
        val hooks = h.wrap(inner)
        assertTrue(hooks.canKeepLocal)
        hooks.cleanup(profiles.state.value.profiles.single(), keepLocal = true)
        assertEquals(listOf("inner:true"), order)
        assertNull(store.load("p1"), "even when the app keeps its local data, the pack goes")
        assertFalse(h.syncFor("p1").status.value.lastSyncAtMs != null)
    }

    @Test fun ageReadsInTheRightUnit() {
        assertEquals(AgeText(AgeUnit.NOW, 0), AgeText.of(-5))
        assertEquals(AgeText(AgeUnit.MINUTES, 59), AgeText.of(59 * 60_000L + 5))
        assertEquals(AgeText(AgeUnit.HOURS, 3), AgeText.of(3 * 3_600_000L))
        assertEquals(AgeText(AgeUnit.HOURS, 47), AgeText.of(47 * 3_600_000L))
        assertEquals(AgeText(AgeUnit.DAYS, 2), AgeText.of(48 * 3_600_000L))
    }
}
