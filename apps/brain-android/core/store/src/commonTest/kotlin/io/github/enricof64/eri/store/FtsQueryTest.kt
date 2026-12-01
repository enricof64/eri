// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The search text → FTS4 MATCH expression rules (the same strings the Android app has always sent). */
class FtsQueryTest {
    @Test fun everyWordIsAQuotedPrefix() {
        assertEquals("\"lisb*\" \"may*\"", NotesDb.ftsQuery("lisb  may"))
    }

    @Test fun punctuationIsDroppedAndApostropheSplits() {
        assertEquals("\"l albero*\"", NotesDb.ftsQuery("\"l'albero\""))
        assertEquals("\"città*\"", NotesDb.ftsQuery("città"))
    }

    @Test fun nothingSearchableIsNull() {
        assertNull(NotesDb.ftsQuery("  \"* ( ) "))
        assertNull(NotesDb.ftsQuery(""))
    }
}
