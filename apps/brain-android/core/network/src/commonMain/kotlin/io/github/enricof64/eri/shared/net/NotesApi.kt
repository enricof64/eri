// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.notes.NoteConflictBody
import io.github.enricof64.eri.shared.notes.NoteDrawing
import io.github.enricof64.eri.shared.notes.NoteEriAnswer
import io.github.enricof64.eri.shared.notes.NoteEriRequest
import io.github.enricof64.eri.shared.notes.NoteImage
import io.github.enricof64.eri.shared.notes.NoteList
import io.github.enricof64.eri.shared.notes.NoteWrite
import io.github.enricof64.eri.shared.notes.NotesStatus
import io.github.enricof64.eri.shared.notes.RemoteNote
import io.github.enricof64.eri.shared.notes.Transcript
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.forms.formData
import io.ktor.client.request.forms.submitFormWithBinaryData
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.readRawBytes
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.Headers
import io.ktor.http.HttpHeaders
import io.ktor.http.encodeURLPathPart
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer

/** 412 `notes.conflict`: someone changed the note on the server; [current] is their version. */
class NotesConflictException(val current: RemoteNote?) :
    BrainApiException(412, "notes.conflict", "the note changed on the server meanwhile")

/**
 * The user's notes (SPEC §24) for ONE profile: the server proxies Nextcloud
 * Notes, so the app only knows its own host and token. Errors are
 * [BrainApiException] (`isNetwork` = unreachable), a 412 on [update] is a
 * [NotesConflictException].
 */
class NotesApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
    /** This app's push device id (SPEC brain-assist §188.2): the server leaves it out of the «refresh» of the other phones. */
    private val pushDevice: String? = null,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun status(): NotesStatus = decode(call { http.get("$baseUrl/v1/notes/status") { auth() } }, NotesStatus.serializer())

    /**
     * Every note; incremental with [pruneBefore] (the `last_modified` of the
     * previous pull: unchanged notes come with their id only) and [ifNoneMatch]
     * (the previous list `etag`). null = 304, nothing changed.
     */
    suspend fun list(pruneBefore: Long? = null, ifNoneMatch: String? = null): NoteList? {
        val resp = call(allow304 = true) {
            http.get("$baseUrl/v1/notes") {
                auth()
                pruneBefore?.takeIf { it > 0 }?.let { parameter("prune_before", it) }
                ifNoneMatch?.takeIf { it.isNotBlank() }?.let { header(HttpHeaders.IfNoneMatch, it) }
            }
        }
        if (resp.status.value == 304) return null
        return decode(resp, NoteList.serializer())
    }

    suspend fun get(id: Long): RemoteNote = decode(call { http.get("$baseUrl/v1/notes/$id") { auth() } }, RemoteNote.serializer())

    suspend fun create(note: NoteWrite): RemoteNote = decode(call {
        http.post("$baseUrl/v1/notes") { auth(); json(note) }
    }, RemoteNote.serializer())

    /** Optimistic update: [ifMatch] is the etag the edit started from. */
    suspend fun update(id: Long, note: NoteWrite, ifMatch: String?): RemoteNote = decode(call {
        http.put("$baseUrl/v1/notes/$id") {
            auth()
            ifMatch?.takeIf { it.isNotBlank() }?.let { header(HttpHeaders.IfMatch, quote(it)) }
            json(note)
        }
    }, RemoteNote.serializer())

    suspend fun delete(id: Long) {
        call { http.delete("$baseUrl/v1/notes/$id") { auth() } }
    }

    // ── the trash: Nextcloud's own trash bin, notes only (SPEC §74.5) ───────
    suspend fun trash(): io.github.enricof64.eri.shared.notes.NotesTrash =
        decode(call { http.get("$baseUrl/v1/notes/trash") { auth() } }, io.github.enricof64.eri.shared.notes.NotesTrash.serializer())

    /** Back where it was; the next sync brings it to the phone. */
    suspend fun restoreFromTrash(item: String) {
        call { http.post("$baseUrl/v1/notes/trash/${item.encodeURLPathPart()}/restore") { auth() } }
    }

    suspend fun purgeFromTrash(item: String) {
        call { http.delete("$baseUrl/v1/notes/trash/${item.encodeURLPathPart()}") { auth() } }
    }

    /** «Svuota cestino» of the notes only. */
    suspend fun emptyTrash() {
        call { http.delete("$baseUrl/v1/notes/trash") { auth() } }
    }

    /** Dictation: the server's speech-to-text, nothing stored. */
    suspend fun transcribe(audio: ByteArray, mime: String, lang: String?): String = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/notes/transcribe",
            formData = formData {
                lang?.takeIf { it.isNotBlank() }?.let { append("lang", it) }
                append("audio", audio, Headers.build {
                    append(HttpHeaders.ContentType, mime)
                    append(HttpHeaders.ContentDisposition, "filename=\"dictation.m4a\"")
                })
            },
        ) { auth() }
    }, Transcript.serializer()).text

    /** «Chiedi a ERI» on a note (SPEC §24.5): one model call on the text the phone sends, nothing stored. */
    suspend fun eri(request: NoteEriRequest): NoteEriAnswer = decode(call {
        http.post("$baseUrl/v1/notes/eri") {
            auth()
            contentType(ContentType.Application.Json)
            setBody(BrainJson.encodeToString(NoteEriRequest.serializer(), request))
        }
    }, NoteEriAnswer.serializer())

    /** An image into note [id] (SPEC §24.6): stored next to the note on Nextcloud; returns its Markdown. */
    suspend fun addImage(id: Long, bytes: ByteArray, mime: String, fileName: String = "image"): NoteImage = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/notes/$id/attachments",
            formData = formData {
                append("file", bytes, Headers.build {
                    append(HttpHeaders.ContentType, mime)
                    append(HttpHeaders.ContentDisposition, "filename=\"${fileName.replace("\"", "")}\"")
                })
            },
        ) { auth() }
    }, NoteImage.serializer())

    /** The bytes of an image of note [id] ([path] as written in the note: `.attachments.<id>/<name>`). */
    suspend fun image(id: Long, path: String): ByteArray =
        call { http.get("$baseUrl/v1/notes/$id/attachment") { auth(); parameter("path", path) } }.readRawBytes()

    /**
     * A drawing into note [id] (SPEC §24.7): its PNG and its strokes ([ink], `eri-ink` JSON).
     * Every save is a new pair: the app swaps the drawing's line in the note for the new Markdown.
     */
    suspend fun saveDrawing(id: Long, png: ByteArray, ink: String): NoteDrawing = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/notes/$id/drawings",
            formData = formData {
                append("png", png, Headers.build {
                    append(HttpHeaders.ContentType, "image/png")
                    append(HttpHeaders.ContentDisposition, "filename=\"drawing.png\"")
                })
                append("ink", ink.encodeToByteArray(), Headers.build {
                    append(HttpHeaders.ContentType, "application/json")
                    append(HttpHeaders.ContentDisposition, "filename=\"drawing.ink.json\"")
                })
            },
        ) { auth() }
    }, NoteDrawing.serializer())

    /** The strokes (`eri-ink` JSON) of the drawing of note [id] whose PNG is [path] (as written in the note). */
    suspend fun drawing(id: Long, path: String): String =
        call { http.get("$baseUrl/v1/notes/$id/drawing") { auth(); parameter("path", path) } }.bodyAsText()

    private fun HttpRequestBuilder.auth() {
        bearerAuth(token)
        pushDevice?.let { header("X-Push-Device", it) }
    }

    private fun HttpRequestBuilder.json(note: NoteWrite) {
        contentType(ContentType.Application.Json)
        setBody(BrainJson.encodeToString(NoteWrite.serializer(), note))
    }

    private fun quote(etag: String): String =
        if (etag.startsWith("\"") || etag.startsWith("W/")) etag else "\"$etag\""

    private suspend fun call(allow304: Boolean = false, block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (resp.status.isSuccess() || (allow304 && resp.status.value == 304)) return resp
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        if (resp.status.value == 412) {
            throw NotesConflictException(runCatching { BrainJson.decodeFromString(NoteConflictBody.serializer(), text).note }.getOrNull())
        }
        val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
        throw BrainApiException(
            status = resp.status.value,
            code = detail?.code ?: "http_${resp.status.value}",
            message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
        )
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}
