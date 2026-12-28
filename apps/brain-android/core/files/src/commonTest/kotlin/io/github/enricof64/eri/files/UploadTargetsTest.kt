// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class UploadTargetsTest {
    private val own = Space("nova", manage = true, writable = true, role = "owner", root = "r1")
    private val team = Space("luna", writable = true, role = "write", root = "r2")
    private val ro = Space("docs", role = "read", root = "r3")
    private val onlyFolders = Space("shared", role = "folder", sharedRoots = listOf("f1"))

    @Test fun onlyWritableSpacesWithARootAreOffered() {
        assertEquals(listOf("nova", "luna"), UploadTargets.writable(listOf(own, ro, team, onlyFolders), Capabilities.NATIVE).map { it.name })
    }

    @Test fun aBackendWithoutWriteOffersNothing() {
        assertEquals(emptyList(), UploadTargets.writable(listOf(own), Capabilities(setOf(Capability.BROWSE, Capability.READ))))
    }

    @Test fun lastUsedWinsThenTheOnlyOneThenNone() {
        assertEquals("luna", UploadTargets.preselected(listOf(own, team), "luna")?.name)
        assertEquals("nova", UploadTargets.preselected(listOf(own), null)?.name)
        assertNull(UploadTargets.preselected(listOf(own, team), null))
        assertNull(UploadTargets.preselected(listOf(own, team), "gone"))
    }
}
