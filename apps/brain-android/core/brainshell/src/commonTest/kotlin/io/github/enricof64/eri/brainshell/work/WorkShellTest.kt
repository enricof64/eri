// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.shared.work.HeldComment
import io.github.enricof64.eri.shared.work.Ticket
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * SPEC §77, §131, 834: Progetti (projects, tickets, administration) opens in the space of what it shows; its Back rules and
 * the merge of the lists over every work space. There is no separate shell any more. Fictional data only.
 */
class WorkShellTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val other = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"
    private val two = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))

    @Test fun linkedTargetsOpenInTheirOwnSpace() {
        // the target opens in its space, which the shell's state names (never a global one)
        val opened = WorkNav.openProject(WorkState(), "pr_1", space = work)
        assertEquals(work, opened.space)
        assertEquals(work, WorkNav.openTicket(opened, "ACME-1").space)              // a ticket of that project
        assertNull(WorkNav.back(WorkNav.openTicket(WorkState(tab = WorkTab.TICKET), "ACME-2", other))?.space)
    }

    @Test fun theListsReadEveryWorkSpaceAndSayWhereEachThingLives() {
        val a = WorkUi(
            projects = Part(listOf(SpaceProject(id = "pr_a", name = "Acme"))),
            allOpen = Part(listOf(Ticket(id = "t1", key = "ACME-1"))), mine = Part(emptyList()),
            held = listOf(HeldComment(commentId = "c1")), saved = 3,
        )
        val b = WorkUi(
            projects = Part(listOf(SpaceProject(id = "pr_b", name = "Cliente"))),
            allOpen = Part(listOf(Ticket(id = "t2", key = "CLI-1", spaceId = other))), mine = Part(null, loading = true),
            saved = 7,
        )
        val m = WorkMerge.merge(listOf(work to a, other to b))
        assertEquals(listOf("pr_a", "pr_b"), m.projects.data?.map { it.id })
        assertEquals(listOf("t1", "t2"), m.allOpen.data?.map { it.id })
        assertEquals(emptyList<Ticket>(), m.mine.data); assertTrue(m.mine.loading)
        assertEquals(7L, m.saved.toLong())
        assertEquals(work, m.spaceOf["pr_a"]); assertEquals(other, m.spaceOf["pr_b"])
        assertEquals(work, m.spaceOf["ACME-1"]); assertEquals(other, m.spaceOf["t2"])
        assertEquals(work, m.spaceOf["c1"])
        // one work space: that space's state, plus the index
        val one = WorkMerge.merge(listOf(work to a))
        assertEquals(a.copy(spaceOf = one.spaceOf), one)
        assertEquals(work, one.spaceOf["t1"])
        assertNull(WorkMerge.merge(emptyList()).projects.data)
    }

    @Test fun workNavigation() {
        val s0 = WorkState()
        assertEquals(WorkTab.OGGI, s0.tab)
        val p = WorkNav.openProject(s0, "pr_1", ProjectTab.CODICE)
        assertEquals(WorkTab.PROGETTI, p.tab)
        val t = WorkNav.openTicket(p, "ACME-1")
        // Back: ticket → project → Progetti → Oggi → leave
        assertEquals(p, WorkNav.back(t))
        assertEquals(WorkNav.openProject(s0, "pr_1"), WorkNav.back(p))  // a section → the project home
        assertEquals(WorkState(tab = WorkTab.PROGETTI), WorkNav.back(WorkNav.back(p)!!))
        assertEquals(WorkState(), WorkNav.back(WorkState(tab = WorkTab.PROGETTI)))
        assertNull(WorkNav.back(s0))
        // a tap on a slot closes the project
        assertEquals(WorkState(tab = WorkTab.TICKET), WorkNav.go(t, WorkTab.TICKET))
        assertEquals(t, WorkNav.restore(WorkNav.save(t)))
        assertEquals(WorkState(), WorkNav.restore(listOf("nope")))
    }

    @Test fun projectPageHasEveryDashboardSection() {
        assertEquals(
            listOf(ProjectTab.PANORAMICA, ProjectTab.TICKET, ProjectTab.CODICE, ProjectTab.FILE, ProjectTab.ARCHITETTURA, ProjectTab.MAPPE, ProjectTab.NOTE, ProjectTab.DOCUMENTI, ProjectTab.CHAT, ProjectTab.MEMBRI, ProjectTab.WIKI),
            ProjectTab.entries
        )
    }

    @Test fun projectTabRestoration() {
        val s0 = WorkState()
        val arch = WorkNav.openProject(s0, "pr_1", ProjectTab.ARCHITETTURA)
        assertEquals(ProjectTab.ARCHITETTURA, arch.projectTab)
        // save and restore
        assertEquals(arch, WorkNav.restore(WorkNav.save(arch)))
        // SPEC §147: «File» is a tab like the others, restored by name
        val files = WorkNav.openProject(s0, "pr_1", ProjectTab.FILE)
        assertEquals(files, WorkNav.restore(WorkNav.save(files)))
    }
}
