package io.github.enricof64.eri.chatui.code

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
