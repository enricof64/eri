// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.notices

import io.ktor.client.HttpClient
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.statement.bodyAsText
import io.ktor.http.HttpHeaders
import io.ktor.http.isSuccess
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull

/**
 * The notice list (E12 of docs/dev/eri-files-shared-folders.md): what ERI's filing assistant moved out of the Downloads folder, with
 * a one-tap undo. It reads the server's move log (`GET /v1/filing/log`, spec 999.9). The log's listing carries NO file names by design
 * (they are sealed and opened only for undo), so a notice says when, what kind of move and which space; never a name.
 */
data class Notice(
    val id: String,
    /** Unix seconds. */
    val at: Long,
    val kind: Kind,
    /** The space the file went to. */
    val space: String,
    /** How the decision was made, the log's own words (`rule:r1`, ...). Shown as is, never translated into a promise. */
    val evidence: List<String>,
    val state: State,
) {
    enum class Kind { MOVE, RENAME, SAVE, COPY_DELETE, MKDIR, OTHER }
    enum class State { DONE, UNDONE, FAILED, OTHER }

    /** Only a move that was done, and is not itself an undo, can be taken back. */
    val canUndo: Boolean get() = state == State.DONE && kind != Kind.MKDIR
}

sealed interface NoticesResult {
    data class Ok(val notices: List<Notice>) : NoticesResult
    /** The server does not have filing (or it is off): not an error to show in red. */
    data object NotAvailable : NoticesResult
    data object Unauthorized : NoticesResult
    data object Unreachable : NoticesResult
}

enum class UndoResult { DONE, MOVED_BY_PERSON, NOT_UNDOABLE, NOT_FOUND, UNAUTHORIZED, UNREACHABLE, FAILED }

object NoticeParser {
    private val json = Json { ignoreUnknownKeys = true }

    /** Undo rows (`undo_of` set) are not shown: the row they undo shows as «put back». Unknown kinds and states are kept as OTHER. */
    fun parse(text: String): List<Notice> {
        val rows = (runCatching { json.parseToJsonElement(text).jsonObject["rows"] }.getOrNull() as? JsonArray) ?: return emptyList()
        return rows.mapNotNull { e ->
            val o = e as? JsonObject ?: return@mapNotNull null
            val id = o["id"]?.jsonPrimitive?.contentOrNull ?: return@mapNotNull null
            if (o["undo_of"]?.jsonPrimitive?.contentOrNull != null) return@mapNotNull null
            Notice(
                id = id,
                at = o["ts"]?.jsonPrimitive?.longOrNull ?: 0L,
                kind = when (o["kind"]?.jsonPrimitive?.contentOrNull) {
                    "move" -> Notice.Kind.MOVE
                    "rename" -> Notice.Kind.RENAME
                    "save" -> Notice.Kind.SAVE
                    "copy_delete" -> Notice.Kind.COPY_DELETE
                    "mkdir" -> Notice.Kind.MKDIR
                    else -> Notice.Kind.OTHER
                },
                space = o["space_to"]?.jsonPrimitive?.contentOrNull.orEmpty(),
                evidence = (o["evidence"] as? JsonArray)?.mapNotNull { it.jsonPrimitive.contentOrNull }.orEmpty(),
                state = when (o["state"]?.jsonPrimitive?.contentOrNull) {
                    "done" -> Notice.State.DONE
                    "undone" -> Notice.State.UNDONE
                    "failed" -> Notice.State.FAILED
                    else -> Notice.State.OTHER
                },
            )
        }
    }

    /** The error code of an error body (`{"error":{"code":"filing.moved_by_person"}}`), or null. */
    fun errorCode(text: String): String? =
        runCatching { json.parseToJsonElement(text).jsonObject["error"]?.jsonObject?.get("code")?.jsonPrimitive?.contentOrNull }.getOrNull()
}

/** The two calls of the notice list, to the address of the person's ERI server with the ERI token (not the Files session). */
class NoticesClient(private val http: HttpClient, baseUrl: String, private val token: String) {
    private val base = baseUrl.trimEnd('/')

    suspend fun list(limit: Int = 50): NoticesResult = try {
        val r = http.get("$base/v1/filing/log?limit=${limit.coerceIn(1, 200)}") { header(HttpHeaders.Authorization, "Bearer $token") }
        when {
            r.status.isSuccess() -> NoticesResult.Ok(NoticeParser.parse(r.bodyAsText()).filter { it.kind != Notice.Kind.MKDIR })
            r.status.value == 401 || r.status.value == 403 -> NoticesResult.Unauthorized
            r.status.value == 404 || r.status.value == 409 -> NoticesResult.NotAvailable
            else -> NoticesResult.Unreachable
        }
    } catch (e: Exception) {
        if (e is kotlinx.coroutines.CancellationException) throw e
        NoticesResult.Unreachable
    }

    suspend fun undo(id: String): UndoResult = try {
        val r = http.post("$base/v1/filing/log/${id.encodeSegment()}/undo") { header(HttpHeaders.Authorization, "Bearer $token") }
        when {
            r.status.isSuccess() -> UndoResult.DONE
            r.status.value == 401 || r.status.value == 403 -> UndoResult.UNAUTHORIZED
            r.status.value == 404 -> UndoResult.NOT_FOUND
            r.status.value == 409 -> when (NoticeParser.errorCode(r.bodyAsText())) {
                "filing.moved_by_person" -> UndoResult.MOVED_BY_PERSON
                else -> UndoResult.NOT_UNDOABLE
            }
            else -> UndoResult.FAILED
        }
    } catch (e: Exception) {
        if (e is kotlinx.coroutines.CancellationException) throw e
        UndoResult.UNREACHABLE
    }

    /** A log id is URL-safe base64 from the server; anything else is encoded so a hostile value cannot add a path or a query. */
    private fun String.encodeSegment(): String = buildString {
        for (c in this@encodeSegment) if (c.isLetterOrDigit() || c == '-' || c == '_') append(c) else append('%').append("%02X".format(c.code and 0xFF))
    }
}
