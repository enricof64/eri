// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.notes.Transcript
import io.ktor.client.HttpClient
import io.ktor.client.plugins.websocket.DefaultClientWebSocketSession
import io.ktor.client.plugins.websocket.webSocketSession
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.forms.formData
import io.ktor.client.request.forms.submitFormWithBinaryData
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.Headers
import io.ktor.http.HttpHeaders
import io.ktor.http.isSuccess
import io.ktor.websocket.Frame
import io.ktor.websocket.close
import io.ktor.websocket.readText
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.ClosedReceiveChannelException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * Dictation for any composer (ERI Chat, Code): `POST /v1/app/transcribe`, the
 * server's speech-to-text (the same model as the voice Assist), nothing stored.
 * Errors are [BrainApiException] (`isNetwork` = the server cannot be reached).
 */
class TranscribeApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /** [audio] is a WAV (or m4a with [mime]); [lang] null = the server's default (Italian), `auto` = detect. */
    suspend fun transcribe(audio: ByteArray, lang: String?, mime: String = "audio/wav", fileName: String = "dictation.wav"): String {
        val resp = try {
            http.submitFormWithBinaryData(
                url = "$baseUrl/v1/app/transcribe",
                formData = formData {
                    lang?.takeIf { it.isNotBlank() }?.let { append("lang", it) }
                    append("audio", audio, Headers.build {
                        append(HttpHeaders.ContentType, mime)
                        append(HttpHeaders.ContentDisposition, "filename=\"$fileName\"")
                    })
                },
            ) { bearerAuth(token) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        return decode(resp)
    }

    /**
     * SPEC §91: live dictation over `/v1/app/transcribe/ws` — the PCM goes up
     * while the person speaks, tentative partials come back, the final at
     * `end`. Returns once the server said `ready`; throws [BrainApiException]
     * (`isNetwork`) when it cannot be opened (offline, or a server without it).
     */
    suspend fun openLive(lang: String?): LiveSttChannel {
        val session = try {
            http.webSocketSession(liveTranscribeUrl(baseUrl)) { bearerAuth(token) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        val ch = LiveSttConnection(session)
        try {
            session.send(Frame.Text(LiveSttCodec.hello(lang)))
            when (val first = ch.next()) {
                is LiveSttEvent.Ready -> return ch
                is LiveSttEvent.Error -> throw BrainApiException(0, first.code, first.message)
                else -> throw BrainApiException(0, "network", "live dictation: no ready")
            }
        } catch (e: CancellationException) {
            ch.close()
            throw e
        } catch (e: BrainApiException) {
            ch.close()
            throw e
        } catch (e: Exception) {
            ch.close()
            throw BrainApiException(0, "network", e.message ?: "live dictation closed", e)
        }
    }

    private suspend fun decode(resp: HttpResponse): String {
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        if (!resp.status.isSuccess()) {
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(
                status = resp.status.value,
                code = detail?.code ?: "http_${resp.status.value}",
                message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
            )
        }
        return try {
            BrainJson.decodeFromString(Transcript.serializer(), text).text
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}

/** `wss://host/v1/app/transcribe/ws` from the profile's server URL. */
fun liveTranscribeUrl(serverUrl: String): String =
    assistWebSocketUrl(serverUrl).removeSuffix("/v1/assist/ws") + "/v1/app/transcribe/ws"

/** What the live dictation socket says (SPEC §91). */
sealed class LiveSttEvent {
    data class Ready(val partials: Boolean) : LiveSttEvent()
    /** Tentative: may be revised by the next one, always replaced by [Final]. */
    data class Partial(val text: String) : LiveSttEvent()
    data class Final(val text: String) : LiveSttEvent()
    data class Error(val code: String, val message: String) : LiveSttEvent()
}

/** The socket's JSON, in and out. Unknown messages are null (ignored): the server may add some. */
object LiveSttCodec {
    private val json = Json { ignoreUnknownKeys = true }

    fun hello(lang: String?): String = buildJsonObject {
        put("type", "hello")
        lang?.takeIf { it.isNotBlank() }?.let { put("lang", it) }
    }.toString()

    const val END = """{"type":"end"}"""
    const val CANCEL = """{"type":"cancel"}"""

    fun decode(text: String): LiveSttEvent? {
        val o = runCatching { json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return null
        fun str(k: String) = o[k]?.let { runCatching { it.jsonPrimitive.contentOrNull }.getOrNull() }
        return when (str("type")) {
            "ready" -> LiveSttEvent.Ready(o["partials"]?.let { runCatching { it.jsonPrimitive.booleanOrNull }.getOrNull() } ?: false)
            "partial" -> LiveSttEvent.Partial(str("text").orEmpty())
            "final" -> LiveSttEvent.Final(str("text").orEmpty())
            "error" -> LiveSttEvent.Error(str("code") ?: "error", str("message").orEmpty())
            else -> null
        }
    }
}

/** One live dictation as the voice logic sees it; an interface so it can be faked in tests. */
interface LiveSttChannel {
    /** The next event; null = the socket closed. One reader. */
    suspend fun next(): LiveSttEvent?
    /** PCM16 mono 16 kHz. */
    suspend fun sendPcm(pcm: ByteArray)
    /** No more audio: the server answers with [LiveSttEvent.Final] (or an error) and closes. */
    suspend fun end()
    /** Drop the dictation (nothing transcribed). Never throws. */
    suspend fun close()
}

class LiveSttConnection internal constructor(private val session: DefaultClientWebSocketSession) : LiveSttChannel {
    override suspend fun next(): LiveSttEvent? {
        while (true) {
            val f = try {
                session.incoming.receive()
            } catch (e: ClosedReceiveChannelException) {
                return null
            }
            if (f is Frame.Text) LiveSttCodec.decode(f.readText())?.let { return it }
        }
    }

    override suspend fun sendPcm(pcm: ByteArray) = session.send(Frame.Binary(true, pcm))

    override suspend fun end() = session.send(Frame.Text(LiveSttCodec.END))

    override suspend fun close() {
        runCatching { session.send(Frame.Text(LiveSttCodec.CANCEL)) }
        runCatching { session.close() }
    }
}
