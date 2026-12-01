// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.ArtifactToCode
import io.github.enricof64.eri.chat.code.CodeSessionSource
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.NewSessionStep
import io.github.enricof64.eri.shared.history.CodeCheckout
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.ConversationProjectLabel
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §145: «Manda a ERI Code» on an artifact. Fictional data only. */
class CodeArtifactSendTest {
    private val p1 = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1"
    private val art = "art_0123456789abcdef"
    private val template = "Leggi l'artifact «%1\$s» (id %2\$s) del progetto e "

    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun theChatsProjectIsItsWorkLabelOrItsFoldersLink() {
        val folders = listOf(HistoryProject(id = "f1", brainProjectId = p1), HistoryProject(id = "f2"))
        assertEquals(p1, ArtifactToCode.brainProject(HistoryConversation(id = "c", project = ConversationProjectLabel("f9", brainProjectId = p1)), emptyList()))
        assertEquals(p1, ArtifactToCode.brainProject(HistoryConversation(id = "c", projectId = "f1"), folders))
        assertNull(ArtifactToCode.brainProject(HistoryConversation(id = "c", projectId = "f2"), folders))   // a plain folder
        assertNull(ArtifactToCode.brainProject(HistoryConversation(id = "c"), folders))
        assertNull(ArtifactToCode.brainProject(null, folders))
        assertNull(ArtifactToCode.brainProject(HistoryConversation(id = "c", project = ConversationProjectLabel("f", brainProjectId = "../x")), folders))
    }

    @Test fun theFirstMessageNamesTheArtifact() {
        assertEquals("Leggi l'artifact «Piano login» (id $art) del progetto e ", ArtifactToCode.task(template, "  Piano\n login ", art))
        assertTrue(ArtifactToCode.task(template, "", art).contains("«$art»"))
        assertTrue(ArtifactToCode.task(template, "T", "../x").contains("(id )"))
        assertEquals(art, ArtifactToCode.validId(art))
        for (bad in listOf(null, "", "art_", "ART_1", "art_1/x")) assertNull(ArtifactToCode.validId(bad))
    }

    @Test fun theFolderIsTheWorkRowOrTheCheckoutsOrNone() {
        val rows = listOf(CodeProject("app", git = true, projectId = p1), CodeProject("diary", git = true))
        assertEquals("app", ArtifactToCode.folderFor(rows, p1, null))
        assertEquals("diary", ArtifactToCode.folderFor(rows, "pr_x", CodeCheckout(mode = "worktree", path = "diary")))
        assertNull(ArtifactToCode.folderFor(rows, "pr_x", CodeCheckout(mode = "worktree", path = "gone")))
        assertNull(ArtifactToCode.folderFor(rows, "pr_x", CodeCheckout(mode = "clone", connectionId = "c")))
        assertNull(ArtifactToCode.folderFor(rows, null, CodeCheckout(mode = "worktree", path = "diary")))
    }

    @Test fun aPersonalProjectOpensOnItsFolderWithTheArtifactAndTheDraft() = runTest {
        val f = FakeCode().apply {
            checkoutAnswer = CodeCheckout(projectId = p1, mode = "worktree", path = "demo-app")
            session = session.copy(conversationId = "conv-1")
        }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSessionFromArtifact(p1, "Leggi l'artifact «Piano» (id $art) del progetto e ", art, "Piano")
        val form = vm.state.value.form!!
        assertEquals(listOf(p1), f.checkouts)
        assertEquals("demo-app", form.project)
        assertEquals(NewSessionStep.SOURCE, form.step)
        assertEquals(CodeSessionSource.WORKTREE, form.mode)
        assertEquals(art, form.artifactId)
        assertFalse(form.pickProject)
        vm.create()
        val sent: CodeCreateRequest = f.created.single()
        assertEquals(art, sent.artifactId)
        assertEquals("", sent.task)                     // never sent half-written: it waits in the composer
        assertEquals("conv-1" to "Leggi l'artifact «Piano» (id $art) del progetto e ", vm.drafts.value)
        vm.draftHandled()
        assertNull(vm.drafts.value)
        assertTrue(BrainJson.encodeToString(CodeCreateRequest.serializer(), sent).contains("\"artifact_id\":\"$art\""))
    }

    @Test fun noProjectOrNoFolderLetsThePersonPick() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSessionFromArtifact(null, "x", art, "Piano")
        var form = vm.state.value.form!!
        assertTrue(form.pickProject)
        assertEquals(NewSessionStep.PROJECT, form.step)
        assertTrue(f.checkouts.isEmpty())
        vm.pickProject("demo-app")
        assertFalse(vm.state.value.form!!.pickProject)
        // a project the server cannot open: still the person's pick
        vm.newSessionFromArtifact(p1, "x", art, "Piano")
        form = vm.state.value.form!!
        assertTrue(form.pickProject)
        assertEquals(NewSessionStep.PROJECT, form.step)
        // a malformed id is never sent
        vm.newSessionFromArtifact(null, "x", "../x", "Piano")
        assertNull(vm.state.value.form!!.artifactId)
        assertNull(vm.state.value.form!!.request().artifactId)
    }
}
