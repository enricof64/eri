package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.data.WorkTasks
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §79: «Lavoro: assegnati a me» in ERI Task — read-only, opt-in, opens in Second Brain. Fictional data. */
class WorkListTest {
    private val ws = "ws_01JAAAAAAAAAAAAAAAAAAAAAAA"
    private val tk = "tk_01JAAAAAAAAAAAAAAAAAAAAAA1"

    private fun parse(json: String) = BrainJson.decodeFromString(WorkTasks.serializer(), json)

    @Test fun offByDefaultAndOnlyWhenTheServerAnswers() {
        // the server's answer while the person has not turned it on: no `available`, no items
        val off = parse("""{"list":{"id":"work:assigned","name":"Lavoro: assegnati a me","read_only":true},"enabled":false,"spaces":[],"items":[]}""")
        assertFalse(WorkTaskRules.inDrawer(off))
        assertNull(off.available)
        assertFalse(WorkTaskRules.inDrawer(parse("""{"enabled":true,"available":false,"items":[]}""")))
        assertTrue(WorkTaskRules.inDrawer(parse("""{"enabled":true,"available":true,"items":[]}""")))
        assertFalse(WorkTaskRules.inDrawer(null))
    }

    @Test fun dueFirstAndMeta() {
        val w = parse("""{"enabled":true,"available":true,"items":[
            {"id":"a","key":"ACME-3","title":"Senza data"},
            {"id":"b","key":"ACME-2","title":"Domani","due":"2026-10-16","due_soon":true,"project":{"id":"pr_1","name":"Acme Care"},"space":{"id":"$ws","name":"Lavoro"}},
            {"id":"c","key":"ACME-1","title":"Oggi","due":"2026-10-15"}]}""")
        assertEquals(listOf("c", "b", "a"), WorkTaskRules.sorted(w.items).map { it.id })
        assertEquals("ACME-2 · Acme Care · Lavoro", WorkTaskRules.meta(w.items[1]))
    }

    @Test fun onlyWorkTicketLinksLeaveTheApp() {
        fun link(l: String) = WorkTaskRules.safeLink(parse("""{"items":[{"id":"x","deep_link":"$l"}]}""").items.first())
        assertEquals("brain://work/$ws/tickets/$tk", link("brain://work/$ws/tickets/$tk"))
        assertEquals("brain://work/tickets/$tk", link("brain://work/tickets/$tk"))
        assertNull(link("https://evil.example/x"))
        assertNull(link("brain://chat/abc"))
        assertNull(link("brain://work/$ws/tickets/../../x"))
    }
}
