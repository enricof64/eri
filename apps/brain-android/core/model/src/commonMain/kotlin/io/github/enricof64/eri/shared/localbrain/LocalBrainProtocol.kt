// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.localbrain

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * The "local brain" one app of the family lends to the others (SPEC §16.9):
 * Second Brain owns the on-device model and the on-device brain cache; ERI Chat
 * borrows both through a bound service (Messenger) guarded by a `signature`
 * permission. No model copy in the borrowing app.
 *
 * Wire format: every request and reply is one Android `Message` whose `what` is
 * one of the codes below and whose data Bundle carries [KEY_REQUEST] (an id the
 * caller picks, echoed in every reply) and [KEY_JSON] (the body, one of the
 * classes in this file, encoded with [BrainJson]). Kept here, platform-free, so
 * that both sides agree by construction and the encoding is unit-tested.
 */
object LocalBrainProtocol {
    /** Intent action the service answers (with the provider's package set explicitly). */
    const val ACTION = "io.github.enricof64.eri.action.LOCAL_BRAIN"

    /** Protocol version: a reply from a newer provider is still read leniently. */
    const val VERSION = 1

    const val KEY_REQUEST = "request_id"
    const val KEY_JSON = "json"
    /** [REPLY_TOKEN] carries plain text here instead of [KEY_JSON]. */
    const val KEY_TEXT = "text"
    /** [MSG_TRANSCRIBE] carries PCM16 little-endian mono here (a byte array), next to its [KEY_JSON]. */
    const val KEY_PCM = "pcm"

    /**
     * Longest dictation the provider transcribes in one message: 25 s of 16 kHz
     * PCM16 (800 KB), under the ~1 MB binder transaction limit.
     */
    const val MAX_TRANSCRIBE_SAMPLES = 25 * 16_000

    // requests (caller → provider)
    const val MSG_STATUS = 1
    const val MSG_SEARCH = 2
    const val MSG_GENERATE = 3
    const val MSG_CANCEL = 4
    /** On-device speech-to-text of a short dictation (provider ≥ the version that reports `stt_ready`). */
    const val MSG_TRANSCRIBE = 5

    // replies (provider → caller)
    const val REPLY_STATUS = 101
    const val REPLY_SEARCH = 102
    /** One piece of generated text; many per request. */
    const val REPLY_TOKEN = 103
    /** Generation finished (also after a cancel). */
    const val REPLY_DONE = 104
    const val REPLY_ERROR = 105
    /** The text of a [MSG_TRANSCRIBE], in [KEY_TEXT]. */
    const val REPLY_TRANSCRIPT = 106

    fun encodeStatus(s: LocalBrainStatus): String = BrainJson.encodeToString(LocalBrainStatus.serializer(), s)
    fun decodeStatus(json: String?): LocalBrainStatus? = decode(json) { BrainJson.decodeFromString(LocalBrainStatus.serializer(), it) }

    fun encodeSearch(r: CacheSearchRequest): String = BrainJson.encodeToString(CacheSearchRequest.serializer(), r)
    fun decodeSearch(json: String?): CacheSearchRequest? = decode(json) { BrainJson.decodeFromString(CacheSearchRequest.serializer(), it) }

    fun encodeSearchResult(r: CacheSearchResult): String = BrainJson.encodeToString(CacheSearchResult.serializer(), r)
    fun decodeSearchResult(json: String?): CacheSearchResult? = decode(json) { BrainJson.decodeFromString(CacheSearchResult.serializer(), it) }

    fun encodeGenerate(r: LocalGenerateRequest): String = BrainJson.encodeToString(LocalGenerateRequest.serializer(), r)
    fun decodeGenerate(json: String?): LocalGenerateRequest? = decode(json) { BrainJson.decodeFromString(LocalGenerateRequest.serializer(), it) }

    fun encodeDone(d: LocalGenerateDone): String = BrainJson.encodeToString(LocalGenerateDone.serializer(), d)
    fun decodeDone(json: String?): LocalGenerateDone? = decode(json) { BrainJson.decodeFromString(LocalGenerateDone.serializer(), it) }

    fun encodeTranscribe(r: LocalTranscribeRequest): String = BrainJson.encodeToString(LocalTranscribeRequest.serializer(), r)
    fun decodeTranscribe(json: String?): LocalTranscribeRequest? = decode(json) { BrainJson.decodeFromString(LocalTranscribeRequest.serializer(), it) }

    fun encodeError(e: LocalBrainError): String = BrainJson.encodeToString(LocalBrainError.serializer(), e)
    fun decodeError(json: String?): LocalBrainError? = decode(json) { BrainJson.decodeFromString(LocalBrainError.serializer(), it) }

    private inline fun <T> decode(json: String?, f: (String) -> T): T? =
        json?.let { runCatching { f(it) }.getOrNull() }
}

/** What the provider can do right now. */
@Serializable
data class LocalBrainStatus(
    val version: Int = LocalBrainProtocol.VERSION,
    /** The model file is downloaded, verified and enabled. */
    @SerialName("model_ready") val modelReady: Boolean = false,
    /** The model is in memory now (the first answer will not pay the load). */
    @SerialName("model_loaded") val modelLoaded: Boolean = false,
    @SerialName("model_name") val modelName: String? = null,
    /** What the brain cache holds, per kind, with how fresh it is. */
    val cache: List<CacheKindInfo> = emptyList(),
    /** The on-device speech-to-text is installed: [LocalBrainProtocol.MSG_TRANSCRIBE] works (absent = older provider). */
    @SerialName("stt_ready") val sttReady: Boolean = false,
)

/** The JSON half of [LocalBrainProtocol.MSG_TRANSCRIBE]; the audio travels in [LocalBrainProtocol.KEY_PCM]. */
@Serializable
data class LocalTranscribeRequest(
    @SerialName("sample_rate") val sampleRate: Int = 16_000,
    /** Expected language (`it`, `en`, `fr`); null = the provider's voice setting. */
    val lang: String? = null,
)

@Serializable
data class CacheKindInfo(
    val kind: String,
    val count: Int = 0,
    /** Epoch millis of the last refresh of this kind; 0 = never. */
    @SerialName("cached_at") val cachedAt: Long = 0,
)

/** The kinds of the brain cache. Strings on the wire: a newer provider may add kinds. */
object CacheKinds {
    const val TODAY = "today"
    const val MEMORIES = "memories"
    const val TASKS = "tasks"
    const val CONTACTS = "contacts"
    const val NOTIFICATIONS = "notifications"
    val ALL = listOf(TODAY, MEMORIES, TASKS, CONTACTS, NOTIFICATIONS)
}

@Serializable
data class CacheSearchRequest(
    val query: String,
    /** Empty = every kind. */
    val kinds: List<String> = emptyList(),
    val limit: Int = 8,
    /**
     * Whose cache (multi-user audit, finding 20): the asking app's profile, by
     * server + user id (each app has its own profile ids). The provider searches
     * ONLY the cache of its profile with the same server and user; none = no
     * snippets. Absent (an older caller): answered only when the provider has
     * exactly one profile.
     */
    val server: String? = null,
    @SerialName("user_id") val userId: String? = null,
)

/** One retrievable piece of the brain cache. */
@Serializable
data class CacheSnippet(
    val kind: String,
    /** Short label: a contact's name, an event's summary, "Today 7 Oct". */
    val title: String,
    val text: String,
    /** Where it came from on the server (`memories`, `calendar`, `monica`…). */
    val source: String = "",
    /** Epoch millis of the refresh that wrote it. */
    @SerialName("cached_at") val cachedAt: Long = 0,
    /** Search score (only in results). */
    val score: Double = 0.0,
)

@Serializable
data class CacheSearchResult(val snippets: List<CacheSnippet> = emptyList())

@Serializable
data class LocalChatMessage(
    /** `system` | `user` | `assistant`. */
    val role: String,
    val text: String,
)

@Serializable
data class LocalGenerateRequest(
    val messages: List<LocalChatMessage>,
    @SerialName("max_tokens") val maxTokens: Int = 512,
    val temperature: Double = 0.4,
)

@Serializable
data class LocalGenerateDone(
    val text: String = "",
    val cancelled: Boolean = false,
    @SerialName("load_ms") val loadMs: Long? = null,
    @SerialName("total_ms") val totalMs: Long? = null,
    /** Backend used (`GPU`, `CPU`). */
    val backend: String? = null,
)

@Serializable
data class LocalBrainError(
    /** [Codes]. */
    val code: String,
    val message: String = "",
) {
    object Codes {
        const val NO_MODEL = "no_model"
        const val BUSY = "busy"
        const val FORBIDDEN = "forbidden"
        const val BAD_REQUEST = "bad_request"
        const val FAILED = "failed"
    }
}
