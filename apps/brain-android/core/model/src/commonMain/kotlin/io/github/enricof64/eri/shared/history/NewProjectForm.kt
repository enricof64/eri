// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import io.github.enricof64.eri.shared.model.ApprovalCard

/**
 * Client-side form for "Nuovo progetto" (SPEC §112): validation, conversion to request, etc.
 * A pure, unit-testable class.
 */
data class NewProjectForm(
    val kind: NewProjectKind = NewProjectKind.SCRATCH,
    val name: String = "",
    val spaceId: String? = null,
    val description: String = "",
    val connectionId: String? = null,
    val repoOwner: String? = null,
    val private: Boolean = true,
    val license: String? = null,
    val gitignore: String? = null,
    val sourceUrl: String = "",
    val gitInit: Boolean = true,
    val brainProject: Boolean = true,
    val openSession: Boolean = false,
    val task: String = "",
    val model: String? = null,
)

/** Validation errors for NewProjectForm. */
enum class NewProjectFormError {
    NAME_REQUIRED,
    NAME_INVALID, // not matching [A-Za-z0-9][A-Za-z0-9._-]{0,99}
    SOURCE_REQUIRED,
    CONNECTION_REQUIRED,
    SESSION_NEEDS_GIT, // local: openSession without gitInit
}

object NewProjectFormLogic {
    private val NAME_REGEX = Regex("^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")

    /** Repo name from GitHub/Forgejo URL, e.g. "https://github.com/acme/tool" -> "tool" */
    fun repoNameFromUrl(url: String?): String? {
        if (url.isNullOrBlank()) return null
        val normalized = url.trim().removeSuffix("/").removeSuffix(".git")
        val segments = normalized.split('/')
        return segments.lastOrNull()?.takeIf { it.isNotBlank() && !it.startsWith("?") }
    }

    /** Validate the form, returning the first error or null if valid. */
    fun validate(form: NewProjectForm): NewProjectFormError? {
        if (form.kind == NewProjectKind.FORK && form.sourceUrl.isBlank()) return NewProjectFormError.SOURCE_REQUIRED
        val nameToValidate = when (form.kind) {
            NewProjectKind.FORK -> form.name.ifEmpty { repoNameFromUrl(form.sourceUrl) }.orEmpty()
            else -> form.name
        }
        if (nameToValidate.isBlank()) return NewProjectFormError.NAME_REQUIRED
        if (!NAME_REGEX.matches(nameToValidate)) return NewProjectFormError.NAME_INVALID

        // Kind-specific validation
        return when (form.kind) {
            NewProjectKind.SCRATCH -> {
                if (form.connectionId == null) NewProjectFormError.CONNECTION_REQUIRED
                else null
            }
            NewProjectKind.FORK -> {
                if (form.sourceUrl.isBlank()) NewProjectFormError.SOURCE_REQUIRED
                else if (form.connectionId == null) NewProjectFormError.CONNECTION_REQUIRED
                else null
            }
            NewProjectKind.LOCAL -> {
                if (form.openSession && !form.gitInit) NewProjectFormError.SESSION_NEEDS_GIT
                else null
            }
        }
    }

    /**
     * Personal connections not usable in work space [spaceConnections] (SPEC §126): no space
     * connection shares their provider+login, so the server would answer 422 `code.connection_not_linked`.
     * Linking one is web-only — this only decides whether to show the hint.
     */
    fun unlinkedConnections(personal: List<CodeForgeConnection>, spaceConnections: List<CodeForgeConnection>): List<CodeForgeConnection> =
        personal.filter { p -> spaceConnections.none { it.provider == p.provider && it.login == p.login } }

    /** Convert validated form to API request. */
    fun toRequest(form: NewProjectForm): NewProjectRequest {
        val finalName = when (form.kind) {
            NewProjectKind.FORK -> form.name.ifEmpty { repoNameFromUrl(form.sourceUrl) }
            else -> form.name
        }

        return NewProjectRequest(
            kind = form.kind.wire,
            name = finalName?.takeIf { it.isNotBlank() },
            spaceId = form.spaceId,
            description = form.description.take(350),
            connectionId = when (form.kind) {
                NewProjectKind.LOCAL -> null
                else -> form.connectionId
            },
            repoOwner = if (form.kind == NewProjectKind.SCRATCH) form.repoOwner else null,
            private = if (form.kind == NewProjectKind.SCRATCH) form.private else true,
            license = if (form.kind == NewProjectKind.SCRATCH) form.license else null,
            gitignore = if (form.kind == NewProjectKind.SCRATCH) form.gitignore else null,
            sourceUrl = if (form.kind == NewProjectKind.FORK) form.sourceUrl else null,
            gitInit = if (form.kind == NewProjectKind.LOCAL) form.gitInit else true,
            brainProject = if (form.kind == NewProjectKind.LOCAL) form.brainProject else true,
            openSession = form.openSession,
            task = form.task.trim().takeIf { it.isNotBlank() },
            model = form.model,
        )
    }
}

/** Where the «Nuovo progetto» sheet stands (one state for app-chat and ERI Work). */
enum class NewProjectPhase { FORM, SUBMITTING, APPROVAL, RUNNING, DONE, ERROR }

/** The sheet's state: the form, the connections to pick from, and the server's answer. */
data class NewProjectUi(
    val form: NewProjectForm = NewProjectForm(),
    /** The connections usable with [form]'s space: personal ones, or a work space's (own + linked). */
    val connections: List<CodeForgeConnection> = emptyList(),
    /** SPEC §126: the person's spaces (personal + work), for the «Dove» picker; <2 = no picker. */
    val spaces: List<NewProjectSpace> = emptyList(),
    /** This profile's OWN personal connections, to flag the ones not linked to a chosen work space. */
    val personalConnections: List<CodeForgeConnection> = emptyList(),
    /** The server refused a write with 422 `code.connection_not_linked`: show the hint even if the heuristic missed it. */
    val connectionNotLinked: Boolean = false,
    /** `web_base` of `GET /v1/integrations`: turns a dashboard path ([NewProjectResult.projectUrl], the «Collega» hint) into an https link. */
    val webBase: String? = null,
    val formError: NewProjectFormError? = null,
    val phase: NewProjectPhase = NewProjectPhase.FORM,
    val result: NewProjectResult? = null,
    val approval: ApprovalCard? = null,
    val deciding: Boolean = false,
    val error: String? = null,
) {
    /** The chosen space is a work space (`ws_…`): only there can a personal connection be unlinked. */
    val isWorkSpace: Boolean get() = form.spaceId?.startsWith("ws_") == true
    /** «Dove: <spazio>» only with the personal space and at least one work space. */
    val showSpaceRow: Boolean get() = spaces.size >= 2
    /** Personal connections the chosen work space cannot use yet (SPEC §126). */
    val unlinkedConnections: List<CodeForgeConnection> get() =
        if (!isWorkSpace) emptyList() else NewProjectFormLogic.unlinkedConnections(personalConnections, connections)
    /** Show the «non è collegata» hint: the heuristic found one, or the server just refused one. */
    val showUnlinkedHint: Boolean get() = isWorkSpace && (unlinkedConnections.isNotEmpty() || connectionNotLinked)

    /** The phase a server answer puts the sheet in. */
    fun with(r: NewProjectResult): NewProjectUi = copy(
        result = r,
        approval = r.approval ?: approval,
        phase = when (r.status) {
            "approval_pending" -> NewProjectPhase.APPROVAL
            "done" -> NewProjectPhase.DONE
            "error", "denied" -> NewProjectPhase.ERROR
            else -> NewProjectPhase.RUNNING
        },
        error = when (r.status) {
            "error" -> r.error ?: r.status
            "denied" -> "denied"
            else -> null
        },
    )
}
