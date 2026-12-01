// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeErrorKind
import io.github.enricof64.eri.chat.code.CodeErrors
import io.github.enricof64.eri.chat.code.CodeMode
import io.github.enricof64.eri.chat.code.CodeSessionSource
import io.github.enricof64.eri.chat.code.CodeText
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.ui.ChatSpaces
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.space_chat_private_hint
import io.github.enricof64.eri.chatui.resources.space_chat_shared_hint
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeProjectRef
import io.github.enricof64.eri.shared.history.CodeSpaceProject
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only («Acme Care» is made up).
class SpacesChatTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val personal = Space("personal:alice", "personal", "Personale", role = "owner")
    private val lavoro = Space(work, "work", "Lavoro", role = "owner")

    private fun spaces(s: SpaceSnapshot, active: Space? = null) =
        ChatSpaces(s, active, "Personal", onSelect = {}, projects = { emptyList() })

    @Test fun noSwitcherEverEveryWorkSpaceListed() {
        // SPEC §78: ERI Chat never shows the switcher; the work spaces give «Recenti» its chips
        assertFalse(spaces(SpaceSnapshot()).visible)
        assertFalse(spaces(SpaceSnapshot(false, listOf(personal, lavoro))).hasWork)
        assertFalse(spaces(SpaceSnapshot(true, listOf(personal))).hasWork)
        val on = spaces(SpaceSnapshot(true, listOf(personal, lavoro), work), lavoro)
        assertFalse(on.visible)
        assertTrue(on.hasWork)
        assertEquals(listOf("Personal", "Lavoro"), on.options.map { it.name })
        assertEquals(work, on.activeOption?.id)
        // the space of a chat vs the open chat's
        assertFalse(on.differs(work))
        assertTrue(on.differs(null))
        assertTrue(on.differs("personal:alice"))
        val home = spaces(SpaceSnapshot(true, listOf(personal, lavoro), null), null)
        assertTrue(home.differs(work))
        assertFalse(home.differs(null))
        assertEquals("Lavoro", home.nameOf(work))
        assertEquals("Personal", home.nameOf(null))
    }

    @Test fun recentsAcrossSpacesOnlyWithoutProjectOrSearch() {
        val f = io.github.enricof64.eri.chat.history.HistoryFilter(everywhere = true)
        assertTrue(f.toQuery().everywhere)
        assertTrue(f.copy(space = work).toQuery().let { it.everywhere && it.space == work })
        // a project or a search reads the open chat's space, as before
        assertFalse(f.copy(projectId = "p1").toQuery().everywhere)
        assertFalse(f.copy(query = "acme").toQuery().everywhere)
        // nothing changes without work spaces
        assertFalse(io.github.enricof64.eri.chat.history.HistoryFilter().toQuery().everywhere)
        val rows = listOf(HistoryConversation("p"), HistoryConversation("w", spaceId = work))
        assertEquals(listOf("p", "w"), io.github.enricof64.eri.chat.history.HistoryPaging.visible(rows, f).map { it.id })
        assertEquals(listOf("p"), io.github.enricof64.eri.chat.history.HistoryPaging.visible(rows, f.copy(space = "personal")).map { it.id })
        assertEquals(listOf("w"), io.github.enricof64.eri.chat.history.HistoryPaging.visible(rows, f.copy(space = work)).map { it.id })
        // the space chip is ignored outside the cross-space list
        assertEquals(listOf("p", "w"), io.github.enricof64.eri.chat.history.HistoryPaging.visible(rows, io.github.enricof64.eri.chat.history.HistoryFilter(space = work)).map { it.id })
    }

    @Test fun crossSpaceRowsCarryTheirSpace() {
        val c = BrainJson.decodeFromString(HistoryConversation.serializer(),
            """{"id":"c1","space_id":"$work","space":{"id":"$work","name":"Lavoro"},"visibility":"project","project":{"id":"f1","name":"Acme Care"}}""")
        assertEquals("Lavoro", c.space?.name)
        val p = BrainJson.decodeFromString(io.github.enricof64.eri.shared.history.HistoryProject.serializer(),
            """{"id":"f1","name":"Acme Care","space_id":"$work","brain_project_id":"pr_1","space":{"id":"$work","name":"Lavoro"}}""")
        assertEquals(work, p.space?.id)
    }

    @Test fun workChatFieldsAreReadAndPersonalRowsUnchanged() {
        val w = BrainJson.decodeFromString(HistoryConversation.serializer(),
            """{"id":"c1","space_id":"$work","author":"alice","visibility":"private","needs_project":false,"can_manage":true,
                "project":{"id":"f1","name":"Acme Care","brain_project_id":"pr_1"}}""")
        assertEquals("Acme Care", w.project?.name)
        assertEquals("private", w.visibility)
        val p = BrainJson.decodeFromString(HistoryConversation.serializer(), """{"id":"c2","title":"x"}""")
        assertNull(p.project); assertNull(p.visibility); assertFalse(p.needsProject)
    }

    @Test fun workSessionRequestCarriesProjectAndVisibility() {
        val f = NewSessionForm(
            projects = listOf(CodeProject("acme-care", git = true, projectId = "pr_1", project = CodeProjectRef("pr_1", "Acme Care"))),
            project = "acme-care", loading = false,
        )
        assertTrue(f.work)
        val r = f.request()
        assertEquals("pr_1", r.projectId); assertEquals("project", r.visibility)
        assertEquals("private", f.copy(private = true).request().visibility)
        val clone = NewSessionForm(spaceProjects = listOf(CodeSpaceProject("pr_2", "Acme Web", primary = "https://forge.example/acme/web.git", clone = true)),
            mode = CodeSessionSource.CLONE, workProject = "pr_2", loading = false)
        assertEquals("pr_2", clone.request().projectId)
        // personal: nothing new is sent (SPEC §55.8, golden)
        val personalForm = NewSessionForm(projects = listOf(CodeProject("demo-app", git = true)), project = "demo-app", loading = false)
        assertFalse(personalForm.work)
        assertNull(personalForm.request().projectId); assertNull(personalForm.request().visibility)
    }

    @Test fun ownerAndRepoFromAForgeUrl() {
        assertEquals("acme" to "web", CodeText.ownerRepo("https://forge.example/acme/web.git"))
        assertEquals("acme" to "web", CodeText.ownerRepo("git@forge.example:acme/web.git"))
        assertEquals("" to "", CodeText.ownerRepo(null))
    }

    @Test fun workErrorCodesAreExplained() {
        assertEquals(CodeErrorKind.SPACE_FORBIDDEN, CodeErrors.kindOf("code.space_forbidden"))
        assertEquals(CodeErrorKind.PROJECT_REQUIRED, CodeErrors.kindOf("code.project_required"))
        assertEquals(CodeErrorKind.NOT_PRIMARY, CodeErrors.kindOf("code.not_primary"))
        assertEquals(CodeErrorKind.MODE_WORK, CodeErrors.kindOf("code.mode_work"))
        assertEquals(CodeErrorKind.PERSONAL_ONLY, CodeErrors.kindOf("code.personal_only"))
        assertEquals(CodeErrorKind.MANAGE_FORBIDDEN, CodeErrors.kindOf("code.manage_forbidden"))
        assertEquals(CodeErrorKind.WORK_ONLY, CodeErrors.kindOf("code.work_only"))
    }

    @Test fun labelsShownOnlyWithMultipleWorkSpaces() {
        // #30: space names shown only with 2+ work spaces
        assertFalse(ChatSpaces.labelsShown(emptyList()))
        assertFalse(ChatSpaces.labelsShown(listOf(null, "personal:alice", work)))
        assertFalse(ChatSpaces.labelsShown(listOf(work, work)))
        assertTrue(ChatSpaces.labelsShown(listOf(work, "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4")))
    }

    @Test fun initialChoiceUsesCurrentOrNoProject() {
        // #30: pre-selection logic for the dialog
        val acme = SpaceProject("pr_acme", "Acme Care")
        val alice = SpaceProject("pr_alice", "Alice")
        val projects = listOf(acme, alice)
        // current project in list → use it
        assertEquals("pr_acme", ChatSpaces.initialChoice(projects, "pr_acme"))
        // current project not in list → NO_PROJECT
        assertEquals(ChatSpaces.NO_PROJECT, ChatSpaces.initialChoice(projects, "pr_9"))
        // no current → NO_PROJECT
        assertEquals(ChatSpaces.NO_PROJECT, ChatSpaces.initialChoice(projects, null))
        // empty list → NO_PROJECT
        assertEquals(ChatSpaces.NO_PROJECT, ChatSpaces.initialChoice(emptyList(), null))
    }

    @Test fun visibilityHintMapsBoolean() {
        // #30: the subtitle text for the private switch
        assertEquals(Res.string.space_chat_private_hint, ChatSpaces.visibilityHint(true))
        assertEquals(Res.string.space_chat_shared_hint, ChatSpaces.visibilityHint(false))
    }

    @Test fun newChatRouteDecision() {
        // SPEC §78: after visiting a work chat (activeSpace = a ws id), a new chat with no folder → PERSONAL
        assertEquals(ChatSpaces.NewChatRoute.PERSONAL, ChatSpaces.newChatRoute(work, null, false, false))
        // a personal folder → PERSONAL
        assertEquals(ChatSpaces.NewChatRoute.PERSONAL, ChatSpaces.newChatRoute(work, null, false, true))
        // a work-project folder → WORK_PROJECT
        assertEquals(ChatSpaces.NewChatRoute.WORK_PROJECT, ChatSpaces.newChatRoute(work, work, true, true))
        // personal active, no folder → HERE
        assertEquals(ChatSpaces.NewChatRoute.HERE, ChatSpaces.newChatRoute(null, null, false, false))
    }
}
