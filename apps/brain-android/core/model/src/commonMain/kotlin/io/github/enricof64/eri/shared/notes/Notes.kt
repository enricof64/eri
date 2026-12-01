// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.notes

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * A note as the server returns it (SPEC §24: `/v1/notes`, a proxy of the
 * user's Nextcloud Notes). In an incremental list (`prune_before`) a note that
 * did not change carries only [id]: see [pruned].
 */
@Serializable
data class RemoteNote(
    val id: Long,
    /** Changes with every edit; sent back as `If-Match` to update it. */
    val etag: String? = null,
    val readonly: Boolean = false,
    val title: String? = null,
    /** Folder path, `/`-separated; empty = no folder. */
    val category: String? = null,
    val content: String? = null,
    val favorite: Boolean? = null,
    /** Last change, seconds since the epoch. */
    val modified: Long? = null,
) {
    /** Unchanged since the `prune_before` of the request: only the id came. */
    val pruned: Boolean get() = content == null && title == null && etag == null
}

/** `GET /v1/notes`. */
@Serializable
data class NoteList(
    val notes: List<RemoteNote> = emptyList(),
    /** Pass it back as `prune_before` on the next pull. */
    @SerialName("last_modified") val lastModified: Long? = null,
    /** Pass it back as `If-None-Match`: 304 when nothing changed. */
    val etag: String? = null,
)

/** Body of `POST /v1/notes` and `PUT /v1/notes/{id}`. */
@Serializable
data class NoteWrite(
    val content: String,
    val title: String? = null,
    val category: String? = null,
    val favorite: Boolean? = null,
    /** When the note was written (an offline edit keeps its own time). */
    val modified: Long? = null,
)

/** `GET /v1/notes/status`: `reason` = `not_linked` | `shared_account` when not configured. */
@Serializable
data class NotesStatus(
    val configured: Boolean = false,
    val reason: String? = null,
    @SerialName("user_id") val userId: String? = null,
)

/** Body of a 412 `notes.conflict`: the server's current version of the note. */
@Serializable
data class NoteConflictBody(val note: RemoteNote? = null)

/** `POST /v1/notes/transcribe`. */
@Serializable
data class Transcript(val text: String = "")

/** `POST /v1/notes/eri` (SPEC §24.5): ERI reads the note the phone shows. */
@Serializable
data class NoteEriRequest(
    /** `brief` (two sentences), `summary` (bullet points) or `tasks` (to-dos in the note). */
    val action: String,
    val title: String = "",
    val content: String = "",
    val lang: String? = null,
)

/** `{text}` for brief / summary, `{tasks}` for tasks. */
@Serializable
data class NoteEriAnswer(val text: String = "", val tasks: List<String> = emptyList())

/** `POST /v1/notes/{id}/attachments` (SPEC §24.6): where the image went and the Markdown for it. */
@Serializable
data class NoteImage(val path: String, val markdown: String)

/**
 * `POST /v1/notes/{id}/drawings` (SPEC §24.7): the PNG every Notes client shows
 * ([path], in [markdown]) and its strokes ([inkPath], ERI Note's `eri-ink` JSON).
 */
@Serializable
data class NoteDrawing(
    val path: String,
    @SerialName("ink_path") val inkPath: String,
    val markdown: String,
)
