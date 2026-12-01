// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertNotNull

class NewProjectFormTest {
    @Test
    fun validateScratchValid() {
        val form = NewProjectForm(
            kind = NewProjectKind.SCRATCH,
            name = "my-app",
            connectionId = "conn_123",
        )
        assertNull(NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateScratchMissingName() {
        val form = NewProjectForm(
            kind = NewProjectKind.SCRATCH,
            name = "",
            connectionId = "conn_123",
        )
        assertEquals(NewProjectFormError.NAME_REQUIRED, NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateScratchInvalidName() {
        val form = NewProjectForm(
            kind = NewProjectKind.SCRATCH,
            name = "-invalid",
            connectionId = "conn_123",
        )
        assertEquals(NewProjectFormError.NAME_INVALID, NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateScratchMissingConnection() {
        val form = NewProjectForm(
            kind = NewProjectKind.SCRATCH,
            name = "my-app",
            connectionId = null,
        )
        assertEquals(NewProjectFormError.CONNECTION_REQUIRED, NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateForkValid() {
        val form = NewProjectForm(
            kind = NewProjectKind.FORK,
            name = "tool",
            connectionId = "conn_123",
            sourceUrl = "https://github.com/acme/tool",
        )
        assertNull(NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateForkMissingSource() {
        val form = NewProjectForm(
            kind = NewProjectKind.FORK,
            name = "tool",
            connectionId = "conn_123",
            sourceUrl = "",
        )
        assertEquals(NewProjectFormError.SOURCE_REQUIRED, NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateForkMissingConnection() {
        val form = NewProjectForm(
            kind = NewProjectKind.FORK,
            name = "tool",
            connectionId = null,
            sourceUrl = "https://github.com/acme/tool",
        )
        assertEquals(NewProjectFormError.CONNECTION_REQUIRED, NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateLocalValid() {
        val form = NewProjectForm(
            kind = NewProjectKind.LOCAL,
            name = "my-project",
            gitInit = true,
            openSession = false,
        )
        assertNull(NewProjectFormLogic.validate(form))
    }

    @Test
    fun validateLocalOpenSessionWithoutGitInit() {
        val form = NewProjectForm(
            kind = NewProjectKind.LOCAL,
            name = "my-project",
            gitInit = false,
            openSession = true,
        )
        assertEquals(NewProjectFormError.SESSION_NEEDS_GIT, NewProjectFormLogic.validate(form))
    }

    @Test
    fun repoNameFromUrl() {
        assertEquals("tool", NewProjectFormLogic.repoNameFromUrl("https://github.com/acme/tool"))
        assertEquals("tool", NewProjectFormLogic.repoNameFromUrl("https://github.com/acme/tool/"))
        assertEquals("tool", NewProjectFormLogic.repoNameFromUrl("https://github.com/acme/tool.git"))
        assertEquals("my-repo", NewProjectFormLogic.repoNameFromUrl("git@github.com:user/my-repo.git"))
        assertNull(NewProjectFormLogic.repoNameFromUrl(null))
        assertNull(NewProjectFormLogic.repoNameFromUrl(""))
    }

    @Test
    fun toRequestScratch() {
        val form = NewProjectForm(
            kind = NewProjectKind.SCRATCH,
            name = "my-app",
            description = "A great app",
            connectionId = "conn_123",
            repoOwner = "acme",
            private = false,
            license = "mit",
            gitignore = "Python",
            openSession = false,
        )
        val req = NewProjectFormLogic.toRequest(form)
        assertEquals("scratch", req.kind)
        assertEquals("my-app", req.name)
        assertEquals("A great app", req.description)
        assertEquals("conn_123", req.connectionId)
        assertEquals("acme", req.repoOwner)
        assertEquals(false, req.private)
        assertEquals("mit", req.license)
        assertEquals("Python", req.gitignore)
        assertNull(req.sourceUrl)
    }

    @Test
    fun toRequestForkWithoutName() {
        val form = NewProjectForm(
            kind = NewProjectKind.FORK,
            name = "",
            sourceUrl = "https://github.com/acme/tool",
            connectionId = "conn_123",
        )
        val req = NewProjectFormLogic.toRequest(form)
        assertEquals("fork", req.kind)
        assertEquals("tool", req.name) // inferred from URL
        assertEquals("https://github.com/acme/tool", req.sourceUrl)
        assertEquals("conn_123", req.connectionId)
    }

    @Test
    fun toRequestLocal() {
        val form = NewProjectForm(
            kind = NewProjectKind.LOCAL,
            name = "my-project",
            gitInit = false,
            brainProject = false,
            openSession = true,
            task = "Create README",
        )
        val req = NewProjectFormLogic.toRequest(form)
        assertEquals("local", req.kind)
        assertEquals("my-project", req.name)
        assertEquals(false, req.gitInit)
        assertEquals(false, req.brainProject)
        assertEquals(true, req.openSession)
        assertEquals("Create README", req.task)
        assertNull(req.connectionId) // local projects don't need connection
    }

    // SPEC §126: the «Dove» space picker and the unlinked-personal-connection hint

    @Test
    fun unlinkedConnectionsFindsOnesTheSpaceCannotUse() {
        val personal = listOf(
            CodeForgeConnection(id = "gh1", provider = "github", label = "GitHub", login = "alice"),
            CodeForgeConnection(id = "fj1", provider = "forgejo", label = "Forgejo", login = "alice"),
        )
        val spaceConnections = listOf(CodeForgeConnection(id = "fj1", provider = "forgejo", label = "Forgejo", login = "alice", linked = true))
        val unlinked = NewProjectFormLogic.unlinkedConnections(personal, spaceConnections)
        assertEquals(listOf("gh1"), unlinked.map { it.id })
    }

    @Test
    fun unlinkedConnectionsEmptyWhenEveryPersonalOneIsUsable() {
        val personal = listOf(CodeForgeConnection(id = "gh1", provider = "github", label = "GitHub", login = "alice"))
        val spaceConnections = listOf(CodeForgeConnection(id = "gh1", provider = "github", label = "GitHub", login = "alice", linked = true))
        assertEquals(emptyList(), NewProjectFormLogic.unlinkedConnections(personal, spaceConnections))
    }

    @Test
    fun showSpaceRowOnlyWithTwoOrMoreSpaces() {
        val one = NewProjectUi(spaces = listOf(NewProjectSpace(id = "personal:alice", kind = "personal", name = "Personale")))
        assertEquals(false, one.showSpaceRow)
        val two = NewProjectUi(spaces = one.spaces + NewProjectSpace(id = "ws_1", kind = "work", name = "Acme"))
        assertEquals(true, two.showSpaceRow)
    }

    @Test
    fun showUnlinkedHintOnlyInAWorkSpace() {
        val gh = CodeForgeConnection(id = "gh1", provider = "github", label = "GitHub", login = "alice")
        val personalSpace = NewProjectUi(form = NewProjectForm(spaceId = "personal:alice"), personalConnections = listOf(gh))
        assertEquals(false, personalSpace.showUnlinkedHint)
        val workSpace = NewProjectUi(form = NewProjectForm(spaceId = "ws_1"), personalConnections = listOf(gh), connections = emptyList())
        assertEquals(true, workSpace.showUnlinkedHint)
        val serverSaidSo = NewProjectUi(form = NewProjectForm(spaceId = "ws_1"), connectionNotLinked = true)
        assertEquals(true, serverSaidSo.showUnlinkedHint)
    }
}
