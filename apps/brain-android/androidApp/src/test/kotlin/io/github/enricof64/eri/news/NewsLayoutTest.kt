// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.news

import kotlin.test.Test
import kotlin.test.assertEquals

class NewsLayoutTest {
    @Test
    fun layoutForSize() {
        assertEquals(NewsLayout.SMALL, NewsLayout.forSize(110f, 110f))
        assertEquals(NewsLayout.SMALL, NewsLayout.forSize(250f, 179f))
        assertEquals(NewsLayout.MEDIUM, NewsLayout.forSize(250f, 180f))
        assertEquals(NewsLayout.SMALL, NewsLayout.forSize(249f, 600f))
        assertEquals(NewsLayout.MEDIUM, NewsLayout.forSize(250f, 299f))
        assertEquals(NewsLayout.LARGE, NewsLayout.forSize(250f, 300f))
        assertEquals(NewsLayout.LARGE, NewsLayout.forSize(411f, 700f))
    }
}
