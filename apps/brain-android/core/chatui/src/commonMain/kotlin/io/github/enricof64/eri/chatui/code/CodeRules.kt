package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chat.code.CodeText
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.net.BrainApiException

/** Whether the person may use ERI Code on this server (Android's `CodeAccess`). */
enum class CodeAccess { UNKNOWN, OK, FORBIDDEN, NOT_CONFIGURED }

/** The pure rules of the Code pages (unit-tested without a screen). */
object CodeRules {
    /** A 403 `code.*` = this person has no ERI Code; `code.not_configured` = the server has none. Anything else is an ordinary failure (null). */
    fun accessOf(e: Throwable): CodeAccess? = when {
        e is BrainApiException && e.code == "code.not_configured" -> CodeAccess.NOT_CONFIGURED
        e is BrainApiException && e.status == 403 && e.code.startsWith("code.") -> CodeAccess.FORBIDDEN
        else -> null
    }

    /** A session of a work space carries the quiet «Work» marker: ONE list, never two sections (owner's rule, SPEC §290). */
    fun isWork(s: CodeSession): Boolean = !s.spaceId.isNullOrBlank()

    /** Newest first (the server already sorts; this keeps a merged or cached list in order). */
    fun ordered(all: List<CodeSession>): List<CodeSession> = all.sortedByDescending { it.updated }

    /** The row's title: the title, else the folder, else the first characters of the id. */
    fun title(s: CodeSession): String = s.title?.takeIf { it.isNotBlank() } ?: s.path?.takeIf { it.isNotBlank() } ?: s.id.take(8)

    /** A work-space session needs a git repository (`direct` and `new` are refused there); a personal one may start in a plain folder. */
    fun canStart(p: CodeProject, work: Boolean): Boolean = p.git || !work

    /** The name of a folder for a row: the last part of its path. */
    fun folderName(p: CodeProject): String = p.project?.name?.takeIf { it.isNotBlank() } ?: p.path.trimEnd('/').substringAfterLast('/').ifBlank { p.path }

    /**
     * The body of `POST /v1/code/sessions` for a session on a local folder, as Android's `NewSessionForm.request`: a `worktree` on a
     * repository (a branch to throw away), `direct` in a folder that is not one; no task (the session opens empty), the server's default
     * model and the classic mode. A work space's project carries `project_id` and the visibility (`project` | `private`).
     */
    fun newRequest(p: CodeProject, work: Boolean, private: Boolean): CodeCreateRequest = CodeCreateRequest(
        mode = if (p.git) "worktree" else "direct", task = "", path = p.path, codeMode = "classic",
        projectId = if (work) p.projectId else null,
        visibility = if (work) (if (private) "private" else "project") else null,
    )

    private val OWNER_RE = Regex("^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")

    /** An owner or repository name of a forge: the same rule as Android's `NewSessionForm` (`.git` is dropped from the repository). */
    fun validOwnerOrRepo(s: String): Boolean = OWNER_RE.matches(s.trim().removeSuffix(".git"))

    /** «Clone»: a known connection and a valid owner and repository. */
    fun cloneValid(f: CloneForm, connections: List<CodeForgeConnection>): Boolean =
        f.connection != null && connections.any { it.id == f.connection } && validOwnerOrRepo(f.owner) && validOwnerOrRepo(f.repo)

    /**
     * The body of `POST /v1/code/sessions` for a fresh clone (`mode: clone`), as Android's `NewSessionForm.request`: the connection, the
     * owner and the repository (`.git` dropped), an empty session in the classic mode; a work space's project carries `project_id`
     * and the visibility.
     */
    fun cloneRequest(f: CloneForm, work: Boolean, private: Boolean): CodeCreateRequest = CodeCreateRequest(
        mode = "clone", task = "", connectionId = f.connection, repoOwner = f.owner.trim(), repoName = f.repo.trim().removeSuffix(".git"),
        codeMode = "classic",
        projectId = if (work) f.workProject else null,
        visibility = if (work) (if (private) "private" else "project") else null,
    )

    /** The owner and repository a work project's primary URL names (to prefill the clone form). */
    fun ownerRepoOf(url: String?): Pair<String, String> = CodeText.ownerRepo(url)

    /** The agent is working or waiting: the stream is expected to be connected. */
    fun isLive(status: String): Boolean = CodeStatus.isActive(status) || status == CodeStatus.IDLE

    /** The status tones of the chip. */
    enum class Tone { ACTIVE, WAITING, IDLE, DONE, BAD }

    fun tone(status: String): Tone = when (status) {
        CodeStatus.RUNNING, CodeStatus.STARTING, CodeStatus.QUEUED -> Tone.ACTIVE
        CodeStatus.WAITING_APPROVAL, CodeStatus.PENDING_APPROVAL -> Tone.WAITING
        CodeStatus.FINISHED, CodeStatus.DISCARDED -> Tone.DONE
        CodeStatus.DENIED, CodeStatus.ERROR -> Tone.BAD
        else -> Tone.IDLE
    }

    /** «12 s», minutes, hours, days since [epochSeconds], as whole numbers of the largest unit (0 unit = «now»). */
    fun ago(epochSeconds: Double, nowMillis: Long): Pair<AgoUnit, Int> {
        val s = ((nowMillis / 1000.0 - epochSeconds).coerceAtLeast(0.0)).toInt()
        return when {
            s < 60 -> AgoUnit.NOW to 0
            s < 3600 -> AgoUnit.MIN to s / 60
            s < 86400 -> AgoUnit.HOUR to s / 3600
            else -> AgoUnit.DAY to s / 86400
        }
    }

    enum class AgoUnit { NOW, MIN, HOUR, DAY }
}
