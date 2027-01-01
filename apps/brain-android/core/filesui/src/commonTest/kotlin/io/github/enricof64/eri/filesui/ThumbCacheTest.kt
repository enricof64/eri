// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FileItem
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertNull

class ThumbCacheTest {
    @Test fun theLeastRecentlyUsedEntryGoesFirst() {
        val c = ThumbCache<String>(capacity = 2)
        c.put("a", "1"); c.put("b", "2")
        assertEquals("1", c.get("a"))   // a is now the most recent
        c.put("c", "3")
        assertNull(c.get("b")); assertEquals("1", c.get("a")); assertEquals("3", c.get("c"))
        assertEquals(2, c.size)
    }

    @Test fun aNewRevisionOfTheSameFileIsANewEntry() {
        val a = FileItem(id = "i1", name = "Nova.png", etag = "1-aa")
        assertNotEquals(ThumbCache.key("luna", a), ThumbCache.key("luna", a.copy(etag = "2-bb")))
    }
}
