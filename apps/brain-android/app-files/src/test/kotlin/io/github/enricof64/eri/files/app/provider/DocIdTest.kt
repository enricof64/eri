// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class DocIdTest {
    @Test fun aRoundTripKeepsEveryPart() {
        val id = DocId.encode("profile-1", "personal-nova", "0190c0de-0000-7000-8000-000000000042")
        assertEquals(DocRef("profile-1", "personal-nova", "0190c0de-0000-7000-8000-000000000042"), DocId.decode(id))
    }

    @Test fun separatorsPercentAndUnicodeSurvive() {
        for (s in listOf("a:b", "100%", "a/b", "café ☕", "with space", "+plus", "::", "%3A")) {
            val id = DocId.encode("p:1", s, s)
            assertEquals(4, id.split(':').size, "only the three separators are plain colons: $id")
            assertEquals(DocRef("p:1", s, s), DocId.decode(id))
        }
    }

    @Test fun anEmptyItemIsTheRootOfTheSpace() {
        val ref = DocId.decode(DocId.rootOf("p", "s"))!!
        assertTrue(ref.isRoot)
        assertEquals("", ref.item)
        // and it is not the id of a roots-list entry
        assertNotEquals(DocId.rootId("p", "s"), DocId.rootOf("p", "s"))
    }

    @Test fun garbageIsNullNeverAnException() {
        for (s in listOf(null, "", "x", "v1", "v1:p", "v1:p:s", "v1:p:s:i:extra", "v2:p:s:i", "V1:p:s:i", "v1::s:i", "v1:p::i", "v1:%ZZ:s:i", "/etc/passwd")) {
            assertNull(DocId.decode(s), "$s")
        }
    }

    @Test fun aRootListIdRoundTripsAndRejectsOtherShapes() {
        assertEquals("p 1" to "s:2", DocId.decodeRoot(DocId.rootId("p 1", "s:2")))
        assertNull(DocId.decodeRoot(DocId.rootOf("p", "s")))
        assertNull(DocId.decodeRoot("v1:p"))
        assertNull(DocId.decodeRoot(null))
    }

    @Test fun theLogTagIsShortAndRevealsNothing() {
        val id = DocId.encode("profile-1", "personal-nova", "item-1")
        val tag = DocId.logTag(id)
        assertEquals(8, tag.length)
        assertFalse(id.contains(tag) || tag.contains("nova"))
        assertEquals(tag, DocId.logTag(id))
        assertNotEquals(tag, DocId.logTag(id + "x"))
    }
}
