// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.ui.work.WorkLauncher
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §77, §131: which icon started the app decides the lens (the Intent side of the Lavoro shell; its navigation is `WorkShellTest` of :core:brainshell). */
class WorkLauncherTest {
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
