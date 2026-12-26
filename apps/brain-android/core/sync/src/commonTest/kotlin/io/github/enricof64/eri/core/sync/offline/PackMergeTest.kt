// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.Contact
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The merge rules of SPEC 898.3 on invented data. */
class PackMergeTest {
    private fun mem(id: String, at: String, tags: List<String> = emptyList()) = PackMemory(id, "text $id", null, tags, at)
    private fun pack(
        cursor: String = "2026-01-01T10:00:00+00:00",
        incremental: Boolean = false,
        errors: Map<String, String> = emptyMap(),
        pinned: List<PackMemory> = emptyList(),
        recent: List<PackMemory> = emptyList(),
        tasks: List<BrainTask> = emptyList(),
        contacts: List<Contact> = emptyList(),
        user: String = "ada",
    ) = OfflinePack(1, cursor, cursor, user, incremental, false, errors, null, contacts, PackMemories(pinned, recent), tasks)

    @Test fun firstPullIsStoredAsIs() {
        val s = PackMerge.apply(null, pack(recent = listOf(mem("a", "2026-01-01"))), 1000)
        assertEquals(1000, s.savedAtMs)
        assertEquals(1000, s.fullAtMs)
        assertEquals(listOf("a"), s.pack.memories.recent.map { it.id })
    }

    @Test fun incrementalMergesRecentByIdNewestFirstAndReplacesTheRest() {
        val first = PackMerge.apply(null, pack(recent = listOf(mem("a", "2026-01-01"), mem("b", "2026-01-02")), tasks = listOf(BrainTask("t1", "old"))), 1000)
        val inc = pack(cursor = "2026-01-03T00:00:00+00:00", incremental = true, recent = listOf(mem("a", "2026-01-03"), mem("c", "2026-01-02T12")), tasks = listOf(BrainTask("t2", "new")))
        val s = PackMerge.apply(first, inc, 2000)
        assertEquals(listOf("a", "c", "b"), s.pack.memories.recent.map { it.id })
        assertEquals("2026-01-03", s.pack.memories.recent.first().updatedAt)
        assertEquals(listOf("t2"), s.pack.tasks.map { it.id })
        assertEquals("2026-01-03T00:00:00+00:00", s.pack.cursor)
        assertEquals(2000, s.savedAtMs)
        assertEquals(1000, s.fullAtMs, "an incremental pull does not count as full")
        assertFalse(s.pack.incremental)
    }

    @Test fun aFailedSectionKeepsTheStoredCopy() {
        val first = PackMerge.apply(null, pack(tasks = listOf(BrainTask("t1", "keep")), contacts = listOf(Contact("c1", name = "Ada"))), 1000)
        val s = PackMerge.apply(first, pack(errors = mapOf("tasks" to "upstream"), tasks = emptyList(), contacts = emptyList()), 2000)
        assertEquals(listOf("t1"), s.pack.tasks.map { it.id }, "failed section is not wiped")
        assertTrue(s.pack.contacts.isEmpty(), "a section that did not fail is replaced, even by nothing")
        assertEquals(2000, s.fullAtMs)
    }

    @Test fun cursorDoesNotAdvanceWhenMemoriesFailed() {
        val first = PackMerge.apply(null, pack(recent = listOf(mem("a", "2026-01-01"))), 1000)
        val inc = pack(cursor = "2026-02-01T00:00:00+00:00", incremental = true, errors = mapOf("memories" to "x"))
        val s = PackMerge.apply(first, inc, 2000)
        assertEquals("2026-01-01T10:00:00+00:00", s.pack.cursor)
        assertEquals(listOf("a"), s.pack.memories.recent.map { it.id })
    }

    @Test fun aPinnedMemoryLeavesRecent() {
        val first = PackMerge.apply(null, pack(recent = listOf(mem("a", "2026-01-01"))), 1000)
        val s = PackMerge.apply(first, pack(incremental = true, pinned = listOf(mem("a", "2026-01-05", listOf("pinned")))), 2000)
        assertEquals(listOf("a"), s.pack.memories.pinned.map { it.id })
        assertTrue(s.pack.memories.recent.isEmpty())
    }

    @Test fun anotherPersonsPackNeverMergesIntoTheStoredOne() {
        val first = PackMerge.apply(null, pack(recent = listOf(mem("a", "2026-01-01")), user = "ada"), 1000)
        val s = PackMerge.apply(first, pack(incremental = true, recent = listOf(mem("z", "2026-01-02")), user = "bob"), 2000)
        assertEquals(listOf("z"), s.pack.memories.recent.map { it.id })
        assertEquals(2000, s.fullAtMs)
    }

    @Test fun recentIsBounded() {
        val many = (1..250).map { mem("m$it", "2026-01-01T00:${(it % 60).toString().padStart(2, '0')}") }
        val first = PackMerge.apply(null, pack(recent = many.take(200)), 1000)
        val s = PackMerge.apply(first, pack(incremental = true, recent = many.drop(200)), 2000)
        assertEquals(PackMerge.MAX_RECENT, s.pack.memories.recent.size)
    }

    @Test fun fullIsForcedWhenMissingOldOrAnotherVersion() {
        val s = PackMerge.apply(null, pack(), 1000)
        assertNull(PackMerge.sinceFor(null, 5))
        assertEquals("2026-01-01T10:00:00+00:00", PackMerge.sinceFor(s, 1000 + 60_000))
        assertNull(PackMerge.sinceFor(s, 1000 + PackMerge.FULL_EVERY_MS))
        assertNull(PackMerge.sinceFor(s.copy(pack = s.pack.copy(version = 2)), 2000))
        assertNull(PackMerge.sinceFor(s, 500), "a clock set back asks for a full pull")
    }

    @Test fun serverJsonDecodesWithMixedIdsAndUnknownFields() {
        val json = """{"version":1,"generated_at":"g","cursor":"c","user_id":"ada","incremental":false,"truncated":false,"errors":{"calendar":"x"},
            "person":"Likes tea.","contacts":[{"id":7,"complete_name":"Ada L"}],
            "memories":{"pinned":[{"id":12,"text":"p","tags":["pinned"],"updated_at":"u","future":1}],"recent":[]},
            "tasks":[{"id":"t","title":"T","due_date":"2026-01-02"}],"calendar":[],"documents":[{"doc_id":5,"title":"Lease","source":"s","note":"n"}],"extra":true}"""
        val p = BrainJson.decodeFromString(OfflinePack.serializer(), json)
        assertEquals("Likes tea.", p.personText)
        assertEquals("7", p.contacts.single().id)
        assertEquals("12", p.memories.pinned.single().id)
        assertEquals("5", p.documents.single().docId)
        assertEquals("x", p.errors["calendar"])
    }

    @Test fun stalenessNeverNegative() {
        val s = StoredPack(pack(), 10_000, 10_000)
        assertEquals(0, Staleness.of(s, 5_000).ageMs)
        assertFalse(Staleness.of(s, 10_000 + 3_600_000).veryOld)
        assertTrue(Staleness.of(s, 10_000 + Staleness.VERY_OLD_MS).veryOld)
    }
}

class PackViewsTest {
    private val pack = OfflinePack(
        version = 1, userId = "ada",
        contacts = listOf(
            io.github.enricof64.eri.shared.model.Contact("2", completeName = "Zed Quill"),
            io.github.enricof64.eri.shared.model.Contact("1", completeName = "Ada Lovelace", description = "Mathematician"),
        ),
        memories = PackMemories(
            pinned = listOf(PackMemory("p", "Door code is 0000", "home", listOf("pinned"))),
            recent = listOf(PackMemory("r", "Buy tea", null, emptyList(), "2026-01-02")),
        ),
        calendar = listOf(
            io.github.enricof64.eri.shared.model.CalendarEvent(uid = "e1", summary = "Dentist", start = "2026-01-05T09:00:00", end = "2026-01-05T10:00:00"),
            io.github.enricof64.eri.shared.model.CalendarEvent(uid = "e2", summary = "Trip", start = "2026-01-03", end = "2026-01-08", allDay = true),
            io.github.enricof64.eri.shared.model.CalendarEvent(uid = "e3", summary = "Later", start = "2026-02-01T09:00:00", end = "2026-02-01T10:00:00"),
        ),
    )

    @Test fun memoriesPinnedFirstAndSearchable() {
        assertEquals(listOf("p", "r"), PackViews.memories(pack, "").map { it.id })
        assertEquals(listOf("r"), PackViews.memories(pack, " TEA ").map { it.id })
        val m = PackViews.memories(pack, "door").single()
        assertEquals("home", m.category)
        assertEquals(listOf("pinned"), m.tags)
    }

    @Test fun contactsSortedByNameAndFiltered() {
        assertEquals(listOf("1", "2"), PackViews.contacts(pack, "", 10).map { it.id })
        assertEquals(listOf("1"), PackViews.contacts(pack, "mathem", 10).map { it.id })
        assertEquals(1, PackViews.contacts(pack, "", 1).size)
    }

    @Test fun calendarKeepsWhatTouchesTheRange() {
        assertEquals(listOf("e2", "e1"), PackViews.calendar(pack, "2026-01-04", "2026-01-11").map { it.uid })
        assertEquals(listOf("e2"), PackViews.calendar(pack, "2026-01-01", "2026-01-04").map { it.uid })
        assertEquals(listOf("e3"), PackViews.calendar(pack, "2026-01-30", "2026-02-06").map { it.uid })
    }
}
