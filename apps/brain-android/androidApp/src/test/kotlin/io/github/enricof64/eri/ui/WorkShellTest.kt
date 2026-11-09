package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.shared.work.HeldComment
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.ui.work.Part
import io.github.enricof64.eri.ui.work.ProjectTab
import io.github.enricof64.eri.ui.work.ShellKind
import io.github.enricof64.eri.ui.work.WorkLauncher
import io.github.enricof64.eri.ui.work.WorkLens
import io.github.enricof64.eri.ui.work.WorkLensStore
import io.github.enricof64.eri.ui.work.WorkMerge
import io.github.enricof64.eri.ui.work.WorkNav
import io.github.enricof64.eri.ui.work.WorkState
import io.github.enricof64.eri.ui.work.WorkTab
import io.github.enricof64.eri.ui.work.WorkUi
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * SPEC §77, §131: the Lavoro shell appears ONLY with «Modalità Lavoro» on and a
 * work space; the personal shell (its five slots, its navigation rules —
 * ShellNavTest) is the one of before. Fictional data only.
 */
class WorkShellTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val other = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"
    private val two = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))

    @Test fun personalShellUnlessTheLensIsOnWithAWorkSpace() {
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two), lens = false))         // lens off
        assertEquals(ShellKind.WORK, ShellKind.of(SpaceSnapshot(true, two), lens = true))              // lens on + a work space
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two.take(1)), lens = true))  // no work space
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(false, two), lens = true))         // spaces off
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(), lens = true))
        // a remembered space no longer decides anything
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two, work), lens = false))
        assertFalse(WorkLens.available(SpaceSnapshot(true, two.take(1))))
        assertTrue(WorkLens.available(SpaceSnapshot(true, two)))
    }

    @Test fun lensStartsFromWorkModeUntilTheDeviceChooses() {
        assertFalse(WorkLens.initial(stored = null, workMode = null))     // older server, no choice: off
        assertTrue(WorkLens.initial(stored = null, workMode = true))      // set on the web
        assertFalse(WorkLens.initial(stored = false, workMode = true))    // this device chose
        assertTrue(WorkLens.initial(stored = true, workMode = false))

        val kv = InMemoryKeyValueStorage()
        val store = WorkLensStore(kv)
        assertFalse(store.isOn("p1"))
        store.setDefault("p1", true)
        assertTrue(store.isOn("p1")); assertEquals(true, store.state.value["p1"])
        assertFalse(store.hasChoice("p1"))
        assertFalse(WorkLensStore(kv).isOn("p1"))                         // the web default is not written here
        store.set("p1", false)
        assertFalse(store.isOn("p1")); assertTrue(store.hasChoice("p1"))
        store.setDefault("p1", true)
        assertFalse(store.isOn("p1"))                                      // the device's choice wins
        store.set("p2", true)
        val reloaded = WorkLensStore(kv)                                   // per profile, survives a run
        assertFalse(reloaded.isOn("p1")); assertTrue(reloaded.isOn("p2"))
        reloaded.forget("p2")
        assertFalse(WorkLensStore(kv).isOn("p2"))
    }

    @Test fun deepLinksOpenTheirSpaceAndMayTurnTheLensOn() {
        val snap = SpaceSnapshot(true, two)
        assertEquals(WorkLens.Link.ON, WorkLens.forLink(work, snap))                 // a work space the person has
        assertEquals(WorkLens.Link.UNAVAILABLE, WorkLens.forLink(other, snap))       // one they do not: refused
        assertEquals(WorkLens.Link.UNAVAILABLE, WorkLens.forLink(work, SpaceSnapshot(false, two)))
        assertEquals(WorkLens.Link.KEEP, WorkLens.forLink("personal:alice", snap))
        assertEquals(WorkLens.Link.KEEP, WorkLens.forLink(null, snap))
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

    @Test fun personalBarIsUnchanged() {
        // the personal shell's tabs, in order: a work space must not have touched them
        assertEquals(listOf("OGGI", "AGENDA", "ERI", "MEMORIE", "ALTRO"), ShellTab.entries.map { it.name })
        assertEquals(ShellState(), ShellNav.restore(ShellNav.save(ShellState())))
    }

    @Test fun workNavigation() {
        val s0 = WorkState()
        assertEquals(WorkTab.OGGI, s0.tab)
        val p = WorkNav.openProject(s0, "pr_1", ProjectTab.CODICE)
        assertEquals(WorkTab.PROGETTI, p.tab)
        val t = WorkNav.openTicket(p, "ACME-1")
        // Back: ticket → project → Progetti → Oggi → leave
        assertEquals(p, WorkNav.back(t))
        assertEquals(WorkState(tab = WorkTab.PROGETTI), WorkNav.back(p))
        assertEquals(WorkState(), WorkNav.back(WorkState(tab = WorkTab.PROGETTI)))
        assertNull(WorkNav.back(s0))
        // a tap on a slot closes the project
        assertEquals(WorkState(tab = WorkTab.TICKET), WorkNav.go(t, WorkTab.TICKET))
        assertEquals(t, WorkNav.restore(WorkNav.save(t)))
        assertEquals(WorkState(), WorkNav.restore(listOf("nope")))
    }

    @Test fun projectPageHasEveryDashboardSection() {
        assertEquals(
            listOf(ProjectTab.PANORAMICA, ProjectTab.TICKET, ProjectTab.CODICE, ProjectTab.FILE, ProjectTab.ARCHITETTURA, ProjectTab.MAPPE, ProjectTab.NOTE, ProjectTab.DOCUMENTI, ProjectTab.CHAT, ProjectTab.MEMBRI),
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

    @Test fun launcherIconDecidesTheLens() {
        val main = "android.intent.action.MAIN"
        fun e(cls: String?, action: String? = main, launcher: Boolean = true, data: Boolean = false, history: Boolean = false) =
            WorkLauncher.entry(cls, action, launcher, data, history)
        // «ERI Brain» icon (also onNewIntent on the running activity): the device's lens stays
        assertEquals(WorkLauncher.Entry.PERSONAL, e(WorkLauncher.MAIN))
        // «ERI Work» icon → the lens on
        assertEquals(WorkLauncher.Entry.WORK, e(WorkLauncher.ALIAS))
        assertEquals(WorkLauncher.Entry.WORK, e(WorkLauncher.ALIAS, action = null, launcher = false))
        // relaunched from recents: the current space stays
        assertEquals(WorkLauncher.Entry.NONE, e(WorkLauncher.MAIN, history = true))
        assertEquals(WorkLauncher.Entry.NONE, e(WorkLauncher.ALIAS, history = true))
        // deep link / notification (brain://…?space=…): its own space decides
        assertEquals(WorkLauncher.Entry.NONE, e(WorkLauncher.MAIN, action = "android.intent.action.VIEW", launcher = false, data = true))
        assertEquals(WorkLauncher.Entry.NONE, e(WorkLauncher.MAIN, data = true))
        // internal intents (car, download, wake word: no launcher category) keep the space
        assertEquals(WorkLauncher.Entry.NONE, e(WorkLauncher.MAIN, launcher = false))
        assertEquals(WorkLauncher.Entry.NONE, e(WorkLauncher.MAIN, action = null, launcher = false))
        assertEquals(WorkLauncher.Entry.NONE, e(null))
    }
}
