// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.tasks.data.HandoffStatus
import io.github.enricof64.eri.tasks.data.WorkHandoff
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

    // ── SPEC §434: the hand-off chip ──────────────────────────────────────────

    @Test fun aRowWithoutARecordHasNoChip() {
        val w = parse("""{"items":[{"id":"a","key":"ACME-1","title":"x"},{"id":"b","key":"ACME-2","title":"y","handoff":{"agent":""}}]}""")
        assertNull(WorkTaskRules.chip(w.items[0]))
        assertNull(WorkTaskRules.chip(w.items[1]))        // a record naming nobody draws nothing
    }

    @Test fun theChipNamesTheAgentAndLeadsToItsBoard() {
        val url = "https://eri.example.com/?space=$ws&board=ab12"
        val h = WorkTaskRules.chip(parse("""{"items":[{"id":"a","key":"ACME-1","title":"x","handoff":{"agent":"ab12","name":"Ada","mode":"work","status":"running","board_url":"$url"}}]}""").items.first())!!
        assertEquals("Ada", h.name)
        assertEquals(HandoffStatus.Running, WorkTaskRules.handoffStatus(h))
        assertEquals(url, WorkTaskRules.boardLink(h))
    }

    @Test fun anUnknownStatusIsWaitingAndAnOddLinkIsNotOpened() {
        val h = WorkHandoff(agent = "ab12", status = "teleporting", boardUrl = "https://evil.example/?x=1")
        assertEquals(HandoffStatus.Queued, WorkTaskRules.handoffStatus(h))
        assertNull(WorkTaskRules.boardLink(h))
        assertNull(WorkTaskRules.boardLink(WorkHandoff(agent = "ab12")))        // flag off / no WEB_PUBLIC_URL: plain label
        assertEquals(HandoffStatus.Done, WorkTaskRules.handoffStatus(WorkHandoff(agent = "a", status = "done")))
        assertEquals(HandoffStatus.Failed, WorkTaskRules.handoffStatus(WorkHandoff(agent = "a", status = "failed")))
        assertEquals(HandoffStatus.Blocked, WorkTaskRules.handoffStatus(WorkHandoff(agent = "a", status = "blocked")))
    }
}
