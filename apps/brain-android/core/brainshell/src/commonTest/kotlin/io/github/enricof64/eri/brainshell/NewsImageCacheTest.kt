// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.CropRect
import io.github.enricof64.eri.brainshell.sections.Lru
import io.github.enricof64.eri.brainshell.sections.centreCrop
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class NewsImageCacheTest {

    @Test fun theImageCacheForgetsTheLeastRecentlyUsed() {
        val c = Lru<Long, String>(2)
        c.put(1, "a"); c.put(2, "b")
        assertEquals("a", c[1])      // 1 is now the freshest
        c.put(3, "c")                // evicts 2
        assertNull(c[2])
        assertEquals("a", c[1]); assertEquals("c", c[3])
        assertEquals(2, c.size)
        c.clear()
        assertEquals(0, c.size)
    }

    @Test fun aCentreCropKeepsTheTargetsAspect() {
        assertEquals(CropRect(500, 0, 1000, 1000), centreCrop(2000, 1000, 192, 192))   // landscape into a square: the middle
        assertEquals(CropRect(0, 500, 1000, 1000), centreCrop(1000, 2000, 192, 192))   // portrait into a square
        assertEquals(CropRect(0, 0, 640, 320), centreCrop(640, 320, 640, 320))        // already right
        assertEquals(CropRect(0, 200, 800, 400), centreCrop(800, 800, 640, 320))      // a square into 2:1
        assertEquals(CropRect(0, 0, 1, 1), centreCrop(0, 0, 192, 192))                // nothing to crop
    }
}
