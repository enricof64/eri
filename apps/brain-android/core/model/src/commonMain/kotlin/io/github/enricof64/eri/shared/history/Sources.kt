// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Citations of an answer and the per-user chat preferences (SPEC §37). Every
// field has a default: a source the server enriches later still decodes.

/**
 * One numbered source of an answer (SPEC §37.1): `[n]` in the text points to
 * it. Always something a tool returned in that turn: a web page ([KIND_WEB],
 * [url]) or a Brain document ([KIND_BRAIN], [docId], opened in the app).
 */
@Serializable
data class ChatSource(
    val n: Int = 0,
    /** [KIND_WEB] | [KIND_BRAIN]; anything else is shown like a web source. */
    val kind: String = KIND_WEB,
    val title: String = "",
    val url: String? = null,
    val domain: String? = null,
    /** Brain document (`paperless:12`), for `GET /v1/app/document?doc_id=`. */
    @SerialName("doc_id") val docId: String? = null,
    /** Brain connector (`paperless`, `nextcloud`, …). */
    val source: String? = null,
    /** The document in its own app (Paperless, Nextcloud…), when known. */
    val link: String? = null,
    /** Whose Brain the document belongs to (the `user_id=` of the document call). */
    @SerialName("user_id") val userId: String? = null,
    /** Web: the page was actually read (`read_url`), not only found by a search. */
    val read: Boolean? = null,
    /** Brain (SPEC §153.3): the chunk the answer read (the `index` of `GET /v1/app/document`'s chunks). */
    val chunk: Int? = null,
    /** Brain (SPEC §153.3): its page, when ingestion stored one. */
    val page: Int? = null,
    /** Brain (SPEC §153.3): the document's own words to highlight (an extraction's evidence). */
    val quote: String? = null,
) {
    val isBrain: Boolean get() = kind == KIND_BRAIN

    companion object {
        const val KIND_WEB = "web"
        const val KIND_BRAIN = "brain"
    }
}

/** A chunk of a Brain document. */
@Serializable
data class BrainDocumentChunk(
    val text: String = "",
    /** The chunk's index in the document (SPEC §153.3: a source's `chunk` points at it). */
    val index: Int? = null,
    /** SPEC §156: the PDF pages the chunk spans (1-based), when ingestion stored them. */
    @SerialName("page_start") val pageStart: Int? = null,
    @SerialName("page_end") val pageEnd: Int? = null,
)

/** `GET /v1/app/document?doc_id=&user_id=` (SPEC §37.1): what the app shows of a cited Brain document. */
@Serializable
data class BrainDocument(
    val title: String? = null,
    val chunks: List<BrainDocumentChunk> = emptyList(),
    val link: String? = null,
    /**
     * SPEC §156: the original PDF, as a path under the assist API base
     * (`/v1/app/document/file?…`); null when the server cannot serve it.
     */
    @SerialName("file_url") val fileUrl: String? = null,
) {
    /** The document's text: its chunks, in order, separated by a blank line. */
    val text: String get() = chunks.map { it.text.trim() }.filter { it.isNotEmpty() }.joinToString("\n\n")
}

/** `GET/PUT /v1/app/chat/prefs` (SPEC §37.3): the user's chat preferences, the same on every device. */
@Serializable
data class ChatPrefs(
    /** Show the «Ragionamento» block above answers; false = hidden entirely. */
    @SerialName("show_thinking") val showThinking: Boolean = true,
    /** «Tono ironico»: dry, light jokes in typed chats, never on serious topics; null = older server or not changed. */
    @SerialName("ironic_tone") val ironicTone: Boolean? = null,
    /** «Pensiero» starts ON in new chats; null = older server (or not sent: unchanged). */
    @SerialName("reasoning_default") val reasoningDefault: Boolean? = null,
    /** Default reasoning level; null = the model's default. In a PUT, "" clears it. */
    @SerialName("reasoning_level") val reasoningLevel: String? = null,
    /** Default chat model id; null = automatic. In a PUT, "" clears it. */
    @SerialName("default_model") val defaultModel: String? = null,
    /** «Modalità Lavoro» for a device that has no choice of its own yet (SPEC §131, set on the web); null = older server / unchanged. */
    @SerialName("work_mode") val workMode: Boolean? = null,
    /** SPEC §312.5b: `playful` (default) | `calm` | `off`; null = older server / unchanged. In a PUT, "" clears it. */
    val animations: String? = null,
    /**
     * Language policy: the language ERI WRITES in for this person (notes in contacts, briefs, summaries, notifications),
     * `it` | `en` | `fr`; null = not chosen yet / older server / unchanged. Not the language the person types.
     */
    @SerialName("content_language") val contentLanguage: String? = null,
    /**
     * SPEC §73.3: the cloud models the person pinned to the top of the picker, in their order. null = never customised
     * (same as none pinned: no provider is favoured), empty = none pinned on purpose. In a PUT, null = unchanged.
     */
    @SerialName("pinned_models") val pinnedModels: List<String>? = null,
    /**
     * SPEC §915: split a message with several independent questions into cards (the chat board). Off unless the person
     * turned it on, on the web; null = older server / unchanged (it must stay null in a PUT: another pref's save never touches it).
     */
    val board: Boolean? = null,
)
