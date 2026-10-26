package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.ui.work.ProjectTab
import io.github.enricof64.eri.ui.work.ShellKind
import io.github.enricof64.eri.ui.work.WorkLauncher
import io.github.enricof64.eri.ui.work.WorkNav
import io.github.enricof64.eri.ui.work.WorkState
import io.github.enricof64.eri.ui.work.WorkTab
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/**
 * SPEC §77: the Lavoro shell appears ONLY in a work space; the personal shell
 * (its five slots, its navigation rules — ShellNavTest) is the one of before.
 */
class WorkShellTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val other = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"
    private val two = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))

    @Test fun personalShellUnlessAWorkSpaceIsActive() {
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot()))                       // spaces off
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two, null)))        // personal chosen
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(false, two, work)))       // flag turned off
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two, other)))       // a space no longer listed
        assertEquals(ShellKind.WORK, ShellKind.of(SpaceSnapshot(true, two, work)))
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
            listOf(ProjectTab.PANORAMICA, ProjectTab.TICKET, ProjectTab.CODICE, ProjectTab.ARCHITETTURA, ProjectTab.NOTE, ProjectTab.DOCUMENTI, ProjectTab.CHAT, ProjectTab.MEMBRI),
            ProjectTab.entries
        )
    }

    @Test fun projectTabRestoration() {
        val s0 = WorkState()
        val arch = WorkNav.openProject(s0, "pr_1", ProjectTab.ARCHITETTURA)
        assertEquals(ProjectTab.ARCHITETTURA, arch.projectTab)
        // save and restore
        assertEquals(arch, WorkNav.restore(WorkNav.save(arch)))
    }

    @Test fun launcherOpensTheLastWorkSpace() {
        val three = two + Space(other, "work", "Cliente")
        assertEquals(other, WorkLauncher.pick(other, SpaceSnapshot(true, three, null)))
        assertEquals(work, WorkLauncher.pick("ws_gone", SpaceSnapshot(true, three, null)))     // left that one: the first
        assertNull(WorkLauncher.pick(work, SpaceSnapshot(false, three, null)))                  // spaces off: plain Second Brain
        assertNull(WorkLauncher.pick(null, SpaceSnapshot(true, two.take(1), null)))            // no work space
    }

    @Test fun launcherIconDecidesTheSpace() {
        val main = "android.intent.action.MAIN"
        fun e(cls: String?, action: String? = main, launcher: Boolean = true, data: Boolean = false, history: Boolean = false) =
            WorkLauncher.entry(cls, action, launcher, data, history)
        // «ERI Brain» icon → personal, every time (also onNewIntent on the running activity)
        assertEquals(WorkLauncher.Entry.PERSONAL, e(WorkLauncher.MAIN))
        // «ERI Work» icon → work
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
