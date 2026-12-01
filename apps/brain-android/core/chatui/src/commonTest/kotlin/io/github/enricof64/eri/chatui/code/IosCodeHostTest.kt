// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chatui.panel.PanelNotice
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** What the shared ERI Code screens ask of iOS (SPEC 750): the gate before an approval, notices, links, the clipboard. */
@OptIn(ExperimentalCoroutinesApi::class)
class IosCodeHostTest {
    private fun gate(result: Boolean?) = object : ApprovalGate { override suspend fun unlock(title: String) = result }

    private class Probe {
        val notice = PanelNotice()
        val opened = mutableListOf<String>()
        val copied = mutableListOf<String>()
    }

    private fun host(g: ApprovalGate?, p: Probe) =
        IosCodeHost(TestScope(UnconfinedTestDispatcher()), g, p.notice, { p.opened += it }, { p.copied += it })

    @Test fun anApprovalRunsOnlyAfterTheUnlock() {
        var ran = 0; var noLock = 0
        val p = Probe()
        host(gate(true), p).unlockThen("t", "s", { noLock++ }) { ran++ }
        assertEquals(1, ran); assertEquals(0, noLock)
        host(gate(false), p).unlockThen("t", "s", { noLock++ }) { ran++ }
        assertEquals(1, ran, "refused or cancelled: nothing runs"); assertEquals(0, noLock)
        host(gate(null), p).unlockThen("t", "s", { noLock++ }) { ran++ }
        assertEquals(1, ran, "no lock on the device: the approval does not run"); assertEquals(1, noLock)
        host(null, p).unlockThen("t", "s", { noLock++ }) { ran++ }
        assertEquals(1, ran, "no gate at all: never approved"); assertEquals(2, noLock)
    }

    @Test fun aToastIsTheNoticeLineAndOnlyHttpsLinksOpenThroughTheBrowserCall() {
        val p = Probe()
        val h = host(null, p)
        h.toast("Saved")
        assertEquals("Saved", p.notice.text)
        h.openHttps("https://example.org/x"); h.openHttps("http://example.org/x"); h.openHttps("javascript:alert(1)")
        assertEquals(listOf("https://example.org/x"), p.opened)
        h.openUrl("brain://code/abc")
        assertTrue("brain://code/abc" in p.opened)
        h.copyText("label", "text")
        assertEquals(listOf("text"), p.copied)
    }
}
