// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.screens.ListAccent
import io.github.enricof64.eri.tasks.screens.ListAccents
import kotlin.test.Test
import kotlin.test.assertEquals

/** The dot colours must be the same on every platform: `hashed()` leans on String.hashCode, pinned here. */
class ListAccentsTest {
    @Test fun knownNames() {
        assertEquals(ListAccent.AQUA, ListAccents.of(null, "Home"))
        assertEquals(ListAccent.AQUA, ListAccents.of(null, "Famiglia"))
        assertEquals(ListAccent.LILAC, ListAccents.of(null, "Lavoro"))
        assertEquals(ListAccent.AMBER, ListAccents.of(null, "Personal"))
        assertEquals(ListAccent.NEUTRAL, ListAccents.of(null, "Promemoria"))
    }

    @Test fun hexIsFoldedOntoTheAccents() {
        assertEquals(ListAccent.LILAC, ListAccents.fromHex("#0082c9"))
        assertEquals(ListAccent.ROSE, ListAccents.fromHex("#ff0000"))
        assertEquals(ListAccent.NEUTRAL, ListAccents.fromHex("#808080"))
    }

    @Test fun hashedIsStable() {
        // "studio".hashCode() % 3 == 0 -> AMBER: the same list gets the same colour on JVM and Native
        assertEquals(ListAccent.AMBER, ListAccents.hashed("Studio"))
        assertEquals(ListAccents.hashed("Viaggi"), ListAccents.hashed("viaggi"))
    }

    @Test fun listDotsAreDataColours() {
        assertEquals(ListAccent.AQUA, ListAccents.of("#0082C9", "Famiglia"))        // a known name wins over Nextcloud's blue
        assertEquals(ListAccent.AQUA, ListAccents.of(null, "Family Calendar"))
        assertEquals(ListAccent.AMBER, ListAccents.of(null, "Personali"))
        assertEquals(ListAccent.ROSE, ListAccents.of("#E53935", "Viaggi"))
        assertEquals(ListAccent.AMBER, ListAccents.of("#FB8C00", "Viaggi"))
        assertEquals(ListAccent.AQUA, ListAccents.of("#43A047", "Viaggi"))
        assertEquals(ListAccent.LILAC, ListAccents.of("#1E88E5", "Viaggi"))
        assertEquals(ListAccent.NEUTRAL, ListAccents.of("#757575", "Viaggi"))
        kotlin.test.assertNull(ListAccents.fromHex("blue"))
    }
}
