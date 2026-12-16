// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.SpaceRef
import io.github.enricof64.eri.shared.spaces.Space
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class PanelRulesTest {
    private val work = Space(id = "ws_01HZZZZZZZZZZZZZZZZZZZZZZZ", kind = "work", name = "Acme")
    private val personal = Space(id = "personal:enrico", kind = "personal")

    @Test fun everywhereOnlyWithAWorkSpace() {
        assertTrue(PanelRules.everywhere(true, listOf(personal, work)))
        assertFalse(PanelRules.everywhere(true, listOf(personal)))
        assertFalse(PanelRules.everywhere(false, listOf(personal, work)))
    }

    @Test fun theWorkMarkerReadsTheSpaceOrTheSpaceId() {
        assertTrue(PanelRules.isWork(HistoryProject(id = "a", space = SpaceRef("ws_1", "Acme"))))
        assertTrue(PanelRules.isWork(HistoryProject(id = "b", spaceId = "ws_2")))
        assertFalse(PanelRules.isWork(HistoryProject(id = "c")))
        assertNull(PanelRules.workSpaceId(HistoryProject(id = "d", spaceId = " ")))
    }

    @Test fun projectsStayOneListWithSystemFoldersLast() {
        val all = listOf(
            HistoryProject(id = "sys", system = true),
            HistoryProject(id = "w", spaceId = "ws_1", managed = true),
            HistoryProject(id = "gone", archived = true),
            HistoryProject(id = "p"),
        )
        assertEquals(listOf("w", "p", "sys"), PanelRules.projectList(all).map { it.id })
    }

    @Test fun theGalleryHidesArchivedAndHiddenAndOrdersMineSharedPublished() {
        val list = listOf(
            ChatAgent(id = "pub", name = "Zed", shared = true, editable = false),
            ChatAgent(id = "hid", name = "Hidden", hidden = true),
            ChatAgent(id = "arc", name = "Old", archived = true),
            ChatAgent(id = "sh", name = "Team", shared = true, editable = true),
            ChatAgent(id = "b", name = "bravo"),
            ChatAgent(id = "a", name = "Alpha"),
        )
        assertEquals(listOf("a", "b", "sh", "pub"), PanelRules.galleryAgents(list).map { it.id })
    }

    @Test fun glyphIsTheEmojiElseTheInitial() {
        assertEquals("X", PanelRules.glyph(ChatAgent(id = "1", name = "xavier")))
        assertEquals("E", PanelRules.glyph(ChatAgent(id = "2", name = "n", emoji = "E")))
        assertEquals("?", PanelRules.glyph(ChatAgent(id = "3", name = "")))
    }

    @Test fun theStandardRegistryHasTheSixTilesAndAnExtraAreaReplacesAPlaceholder() {
        val base = PanelRegistry.standard()
        assertEquals(listOf("projects", "code", "artifacts", "scheduled", "agents", "studio"), base.areas.map { it.id })
        val mine = ProjectsArea()
        val replaced = PanelRegistry.standard(listOf(mine))
        assertEquals(6, replaced.areas.size)
        assertTrue(replaced.find("projects") === mine)
    }

    @Test fun theSafetyAreaIsAnExtraTileAfterTheStandardSix() {
        val withSafety = PanelRegistry.standard(listOf(SafetyArea()))
        assertEquals(listOf("projects", "code", "artifacts", "scheduled", "agents", "studio", "safety"), withSafety.areas.map { it.id })
        assertEquals(PanelRegistry.SAFETY, withSafety.find("safety")?.id)
    }
}
