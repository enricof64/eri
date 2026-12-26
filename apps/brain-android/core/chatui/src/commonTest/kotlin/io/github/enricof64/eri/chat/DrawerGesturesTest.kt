// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.DrawerGestures
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class DrawerGesturesTest {
    @Test fun withoutSideViewerTheDrawerSwipes() = assertTrue(DrawerGestures.enabled(sideViewerOpen = false, drawerOpen = false))
    @Test fun sideViewerBlocksOpeningBySwipe() = assertFalse(DrawerGestures.enabled(sideViewerOpen = true, drawerOpen = false))
    @Test fun anOpenDrawerCanAlwaysBeSwipedShut() = assertTrue(DrawerGestures.enabled(sideViewerOpen = true, drawerOpen = true))
}
