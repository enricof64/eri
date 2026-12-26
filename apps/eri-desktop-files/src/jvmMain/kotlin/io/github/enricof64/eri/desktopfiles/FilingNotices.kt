// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.statement.bodyAsText
import io.ktor.http.HttpStatusCode
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

private val noticeJson = Json { ignoreUnknownKeys = true }

/**
 * One line of what the filing assistant did (E12), from its move log (`GET /v1/filing/log`, docs/brain-assist/spec/0999-eri-filing-assistant.md).
 * The log route sends ids, evidence codes and states and, on purpose, NO names. [nameFrom], [nameTo] and [folderTo] are read when a server sends
 * them (a later route may) and are otherwise null: the list then says "a file" and the space it went to.
 */
@Serializable
data class FilingNotice(
    val id: String,
    val ts: Long = 0,
    val kind: String = "move",
    val state: String = "done",
    val evidence: List<String> = emptyList(),
    @SerialName("space_from") val spaceFrom: String? = null,
    @SerialName("space_to") val spaceTo: String? = null,
    @SerialName("undo_of") val undoOf: String? = null,
    @SerialName("name_from") val nameFrom: String? = null,
    @SerialName("name_to") val nameTo: String? = null,
    @SerialName("folder_to") val folderTo: String? = null,
) {
    /** A move that was done and is not itself an undo: one tap puts it back. */
    val undoable get() = state == "done" && undoOf == null && kind != "mkdir"
    val wasUndone get() = state == "undone"
}

sealed interface NoticeResult {
    data class Ok(val notices: List<FilingNotice>) : NoticeResult
    /** The filing assistant is not turned on on this server (409 `filing.off`). */
    data object Off : NoticeResult
    /** This sign-in cannot read the log: it is the person's own app or web sign-in that can (the log is theirs alone). */
    data object NotAllowed : NoticeResult
    data class Unreachable(val message: String) : NoticeResult
}

sealed interface UndoResult {
    data object Done : UndoResult
    /** The person moved it themselves since: nothing was changed (409 `filing.moved_by_person`). */
    data object MovedByPerson : UndoResult
    data object NotUndoable : UndoResult
    data class Failed(val message: String) : UndoResult
}

/** What the notice screen needs; [HttpFilingNotices] is the real one, a test passes a fake. */
interface FilingNoticeSource {
    suspend fun notices(limit: Int = 50): NoticeResult
    suspend fun undo(id: String): UndoResult
}

/** The two routes of the filing assistant, with the person's ERI token. The token goes to brain-assist only. */
class HttpFilingNotices(private val http: HttpClient, private val serverUrl: String, private val token: String) : FilingNoticeSource {
    private fun url(path: String) = serverUrl.trim().trimEnd('/') + path

    override suspend fun notices(limit: Int): NoticeResult {
        if (TransportPolicy.refusesPlainHttp(serverUrl)) return NoticeResult.Unreachable("plain http://")
        if (token.startsWith("erif_")) return NoticeResult.NotAllowed // a device token is the Files server's own credential, not a brain-assist one
        return try {
            val r = http.get(url("/v1/filing/log?limit=${limit.coerceIn(1, 200)}")) { bearerAuth(token) }
            val body = r.bodyAsText()
            when {
                r.status == HttpStatusCode.Conflict && code(body) == "filing.off" -> NoticeResult.Off
                r.status == HttpStatusCode.Unauthorized || r.status == HttpStatusCode.Forbidden -> NoticeResult.NotAllowed
                r.status.value !in 200..299 -> NoticeResult.Unreachable("HTTP ${r.status.value}")
                else -> NoticeResult.Ok(parse(body))
            }
        } catch (e: Exception) {
            NoticeResult.Unreachable(e.message.orEmpty())
        }
    }

    override suspend fun undo(id: String): UndoResult {
        if (TransportPolicy.refusesPlainHttp(serverUrl)) return UndoResult.Failed("plain http://")
        return try {
            val r = http.post(url("/v1/filing/log/${java.net.URLEncoder.encode(id, "UTF-8")}/undo")) { bearerAuth(token) }
            val body = r.bodyAsText()
            when {
                r.status.value in 200..299 -> UndoResult.Done
                r.status == HttpStatusCode.Conflict && code(body) == "filing.moved_by_person" -> UndoResult.MovedByPerson
                r.status == HttpStatusCode.Conflict -> UndoResult.NotUndoable
                else -> UndoResult.Failed("HTTP ${r.status.value}")
            }
        } catch (e: Exception) {
            UndoResult.Failed(e.message.orEmpty())
        }
    }

    companion object {
        /** `{"rows":[...]}`; a row that does not read is skipped, never fatal. */
        fun parse(body: String): List<FilingNotice> = runCatching {
            noticeJson.parseToJsonElement(body).jsonObject["rows"]?.let { it as? kotlinx.serialization.json.JsonArray }.orEmpty().mapNotNull { e ->
                runCatching { noticeJson.decodeFromJsonElement(FilingNotice.serializer(), e) }.getOrNull()
            }
        }.getOrDefault(emptyList())

        private fun code(body: String): String? = runCatching {
            (noticeJson.parseToJsonElement(body).jsonObject["error"] as? JsonObject)?.get("code")?.jsonPrimitive?.contentOrNull
        }.getOrNull()
    }
}

/** The words of the notice list. */
class NoticeTexts(
    val title: String, val intro: String, val empty: String, val off: String, val needsEriToken: String, val unreachable: String,
    val undo: String, val undone: String, val movedByYou: String, val notUndoable: String, val undoFailed: String,
    val refresh: String, val aFile: String, val filedLine: String, val toSpace: String, val state: Map<String, String>, val why: Map<String, String>,
    val kind: Map<String, String>,
)

/** One notice as a sentence of the person's language. Pure: a test reads the strings. */
object NoticeLine {
    fun text(n: FilingNotice, t: NoticeTexts): String {
        val what = n.nameTo ?: n.nameFrom ?: t.aFile
        val where = listOfNotNull(n.spaceTo, n.folderTo).joinToString(" / ").ifEmpty { "?" }
        val head = if (n.kind == "move" || n.kind == "save" || n.kind == "copy_delete") t.filedLine.replace("%1", what).replace("%2", where)
        else "${t.kind[n.kind] ?: n.kind}: $what"
        val reasons = n.evidence.mapNotNull { e -> t.why[e.substringBefore(':')] }.distinct()
        return if (reasons.isEmpty()) head else head + " (" + reasons.joinToString(", ") + ")"
    }
}
