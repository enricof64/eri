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
    val connections: List<CodeForgeConnection> = emptyList(),
    val formError: NewProjectFormError? = null,
    val phase: NewProjectPhase = NewProjectPhase.FORM,
    val result: NewProjectResult? = null,
    val approval: ApprovalCard? = null,
    val deciding: Boolean = false,
    val error: String? = null,
) {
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
