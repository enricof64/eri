// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.history.ProjectLook
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §21.8: picking, un-picking and sending a project's icon and colour. */
class ProjectLookTest {
    private fun wire(p: io.github.enricof64.eri.shared.history.ProjectPatch) =
        BrainJson.encodeToString(io.github.enricof64.eri.shared.history.ProjectPatch.serializer(), p)

    @Test fun tapPicksAndTapAgainClears() {
        assertEquals("🏠", ProjectLook.toggle(null, "🏠"))
        assertEquals("💼", ProjectLook.toggle("🏠", "💼"))
        assertNull(ProjectLook.toggle("🏠", "🏠"))
    }

    @Test fun coloursCompareIgnoringCase() {
        assertTrue(ProjectLook.same("#F4B860", "#f4b860"))
        assertNull(ProjectLook.toggle("#F4B860", "#f4b860"))
        assertFalse(ProjectLook.same(null, "#f4b860"))
    }

    @Test fun everyColourIsAValidServerColour() {
        assertTrue(ProjectLook.COLORS.all { Regex("^#[0-9a-fA-F]{6}$").matches(it) })
    }

    @Test fun pickedIconAndColourAreSent() {
        val p = HistoryProject(id = "p", name = "Casa")
        val json = wire(ProjectLook.patch(p, "Casa", "", "", "🏠", "#7fd6c8", null, null))
        assertTrue("\"icon\":\"🏠\"" in json, json)
        assertTrue("\"color\":\"#7fd6c8\"" in json, json)
    }

    @Test fun clearingAPickedIconAndColourSendsEmptyStrings() {
        val p = HistoryProject(id = "p", name = "Casa", icon = "🏠", color = "#7fd6c8")
        val json = wire(ProjectLook.patch(p, "Casa", "", "", null, null, null, null))
        assertTrue("\"icon\":\"\"" in json, json)
        assertTrue("\"color\":\"\"" in json, json)
    }

    @Test fun nothingPickedAndNothingBeforeSendsNothing() {
        val json = wire(ProjectLook.patch(HistoryProject(id = "p", name = "A"), "A", "", "", null, null, null, null))
        assertFalse("icon" in json, json)
        assertFalse("color" in json, json)
    }
}
