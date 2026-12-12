// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Artifacts (SPEC §18): content the model generates to be looked at next to the
// chat — web pages, SVG, Mermaid, charts, Markdown, code files. Versioned, every
// update is a new immutable version. Every field the server may omit has a
// default, so newer servers with extra fields still decode.

/** The kinds of artifact the server knows (SPEC §18.1). Kept as a wire string in the models: an unknown type still decodes. */
enum class ArtifactType(val wire: String) {
    HTML("html"),
    SVG("svg"),
    MERMAID("mermaid"),
    MARKDOWN("markdown"),
    CODE("code"),
    CHART("chart"),

    /** Binary (SPEC §18): a PDF file. `content` is only a text summary; the bytes come from `/download`. */
    PDF("pdf"),

    /** Office files ERI creates (SPEC §435): binary like [PDF] (`binary:true`, the bytes come from `/download`). */
    DOCX("docx"),
    XLSX("xlsx"),
    PPTX("pptx"),

    /** A file ERI hands over (SPEC §867, `send_file`): binary, any type; the bytes come from `/download`. */
    FILE("file");

    companion object {
        fun fromWire(s: String?): ArtifactType? = entries.firstOrNull { it.wire == s?.trim()?.lowercase() }
    }
}

/**
 * A pointer to one version of an artifact: on assistant messages of the history
 * (`messages[].artifacts`, without `conversation_id`), in the WebSocket `artifact`
 * event and in `done.artifacts`.
 */
@Serializable
data class ArtifactRef(
    val id: String,
    val version: Int = 1,
    val type: String = "",
    val title: String = "",
    val language: String? = null,
    @SerialName("conversation_id") val conversationId: String? = null,
) {
    val kind: ArtifactType? get() = ArtifactType.fromWire(type)
}

/** One stored version, as listed by the API (§18.2). */
@Serializable
data class ArtifactVersion(
    val version: Int,
    val type: String = "",
    val title: String = "",
    val language: String? = null,
    val size: Int = 0,
    @SerialName("message_id") val messageId: String? = null,
    @SerialName("created_at") val createdAt: Double = 0.0,
)

/** An artifact with all its versions (`GET /v1/history/conversations/{id}/artifacts`). */
@Serializable
data class ArtifactSummary(
    val id: String,
    val type: String = "",
    val language: String? = null,
    val title: String = "",
    @SerialName("latest_version") val latestVersion: Int = 1,
    val versions: List<ArtifactVersion> = emptyList(),
    @SerialName("created_at") val createdAt: Double = 0.0,
    @SerialName("updated_at") val updatedAt: Double = 0.0,
    @SerialName("conversation_id") val conversationId: String? = null,
    val owner: String? = null,
    /** Only in the cross-conversation list (`GET /v1/artifacts`). */
    @SerialName("conversation_title") val conversationTitle: String? = null,
)

/** `GET /v1/artifacts`: every artifact the user can read, newest first. */
@Serializable
data class ArtifactPage(
    val results: List<ArtifactSummary> = emptyList(),
    @SerialName("next_before") val nextBefore: Double? = null,
)

@Serializable
data class ArtifactList(
    @SerialName("conversation_id") val conversationId: String? = null,
    val artifacts: List<ArtifactSummary> = emptyList(),
)

/**
 * `GET /v1/artifacts/{id}?version=`: the artifact, its versions, and the content
 * of the requested one (the latest when no version is asked for). `type`/`title`
 * are the artifact's current ones; `version_type`/`version_title` those of
 * [version] (an update may change them).
 */
@Serializable
data class ArtifactContent(
    val id: String,
    val type: String = "",
    val language: String? = null,
    val title: String = "",
    @SerialName("latest_version") val latestVersion: Int = 1,
    val versions: List<ArtifactVersion> = emptyList(),
    @SerialName("conversation_id") val conversationId: String? = null,
    val owner: String? = null,
    val version: Int = 1,
    val content: String = "",
    val size: Int = 0,
    @SerialName("version_title") val versionTitle: String? = null,
    @SerialName("version_type") val versionType: String? = null,
    /** File name for download/share, e.g. `sales-chart.json`. */
    val filename: String = "artifact.txt",
    val mime: String = "text/plain",
    /**
     * True for binary versions (e.g. `pdf`): [content] is then a short human
     * summary, NOT the file, and the bytes come from `GET /v1/artifacts/{id}/download`.
     */
    val binary: Boolean = false,
) {
    /** Type and title of the version shown (they may differ from the latest). */
    val shownType: String get() = versionType ?: type
    val shownTitle: String get() = versionTitle ?: title
}
