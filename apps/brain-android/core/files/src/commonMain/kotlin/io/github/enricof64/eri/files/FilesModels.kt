// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

/** The one JSON configuration of this module: the app's lenient one (unknown keys ignored, nulls dropped). */
val FilesJson = BrainJson

/** Role of the caller in a space, as `GET /v1/files/spaces` says it (`role`). Ordered: a higher role can do what a lower one can. */
enum class SpaceRole(val wire: String) {
    READ("read"), WRITE("write"), OWNER("owner");

    companion object {
        /** An unknown word is READ: never grant by guessing. */
        fun parse(s: String?): SpaceRole = entries.firstOrNull { it.wire == s } ?: READ
    }
}

/** One space the caller can read (`GET /v1/files/spaces`). A space belongs to ONE scope and has the quota; sharing is per space. */
@Serializable
data class Space(
    val name: String,
    val kind: String = "",
    val scope: String = "",
    val writable: Boolean = false,
    val manage: Boolean = false,
    val role: String = "read",
    @SerialName("quota_bytes") val quotaBytes: Long? = null,
    @SerialName("used_bytes") val usedBytes: Long = 0,
    @SerialName("versions_bytes") val versionsBytes: Long = 0,
    val epoch: Long = 0,
    val head: Long = 0,
    /** Item id of the space's root folder. A person who sees only granted folders gets none. */
    val root: String? = null,
    /** The folder ids a person with folder grants only may enter (docs/dev/eri-files-folder-sharing.md); empty for a member of the space. */
    @SerialName("shared_roots") val sharedRoots: List<String> = emptyList(),
) {
    val spaceRole: SpaceRole get() = SpaceRole.parse(role)

    /**
     * True when the caller sees this space only through folders shared with them: the space has no root to list, so the
     * folders come in through [SharedFolder] (the Shared tab), never as a space of its own.
     */
    val folderOnly: Boolean get() = root == null && sharedRoots.isNotEmpty()
}

@Serializable
data class SpacesResponse(val spaces: List<Space> = emptyList(), val capabilities: ServerCapabilities? = null)

/** The `capabilities` object of `GET /v1/files/spaces`: what this server can do beyond the constant contract. */
@Serializable
data class ServerCapabilities(@SerialName("edit_office") val editOffice: Boolean = false)

/** Document metadata of the pipeline (`doc` of `item_get`, `docs`). Everything optional: a file may not be classified. */
@Serializable
data class DocInfo(
    @SerialName("doc_type") val docType: String? = null,
    val correspondent: String? = null,
    val title: String? = null,
    @SerialName("doc_date") val docDate: String? = null,
    val lang: String? = null,
    val amount: String? = null,
    val currency: String? = null,
    val status: String = "",
    val confidence: Double? = null,
    val summary: String? = null,
    val source: String = "",
    val tags: List<String> = emptyList(),
    val deadlines: List<Deadline> = emptyList(),
)

@Serializable
data class Deadline(
    val id: Long = 0,
    val due: String = "",
    val kind: String = "",
    val description: String = "",
    val done: Boolean = false,
)

@Serializable
data class LockInfo(val owner: String = "", val expires: Long = 0)

/**
 * A file or folder (`item_json` of the server). [path], [space], [doc], [versions] and [lockedBy] come only on `item_get`,
 * search and `docs`, NOT on a folder page: a client that browses carries the folder path down itself (see [FilePath]).
 * `conflict_of` is not exposed by the server (GAPS).
 */
@Serializable
data class FileItem(
    val id: String,
    val name: String,
    @SerialName("is_dir") val isDir: Boolean = false,
    val size: Long = 0,
    /** Unix seconds. */
    val mtime: Long = 0,
    @SerialName("content_rev") val contentRev: Long = 0,
    @SerialName("place_rev") val placeRev: Long = 0,
    /** Files `<content_rev>-<hash16>`, folders `d<dir_rev>`: what `If-Match` takes. */
    val etag: String = "",
    /** BLAKE3 hex of the content; absent for a folder or an unhashed adopted file. */
    val hash: String? = null,
    val parent: String? = null,
    @SerialName("index_policy") val indexPolicy: String = "index",
    @SerialName("dir_rev") val dirRev: Long? = null,
    val path: String? = null,
    val space: String? = null,
    val doc: DocInfo? = null,
    val versions: Int? = null,
    @SerialName("locked_by") val lockedBy: LockInfo? = null,
)

/** One page of a folder (`GET /v1/files/{space}/tree`). [next] is the name to pass as `after`; null at the end. */
@Serializable
data class FolderPage(
    val parent: String? = null,
    /** The folder's own etag (`d<dir_rev>`): the revision a recursive delete is based on. */
    val etag: String = "",
    val items: List<FileItem> = emptyList(),
    val next: String? = null,
)

/** Result of the filename search (`GET /v1/files/search`, `/v1/files/{space}/search`): items WITH `path` and `space`. */
@Serializable
data class SearchResponse(val items: List<FileItem> = emptyList(), val limit: Int = 0)

@Serializable
data class Change(
    val seq: Long,
    val op: String = "",
    val id: String,
    @SerialName("is_dir") val isDir: Boolean = false,
    val parent: String? = null,
    val name: String = "",
    @SerialName("content_rev") val contentRev: Long = 0,
    @SerialName("place_rev") val placeRev: Long = 0,
    val size: Long = 0,
    val hash: String? = null,
    val ts: Long = 0,
    val actor: String = "",
)

/** A page of the journal (`GET /v1/files/{space}/changes`). The cursor is `<epoch>.<seq>`; a 410 is [FilesError.Resync]. */
@Serializable
data class ChangesPage(
    val epoch: Long = 0,
    val cursor: String = "",
    val head: Long = 0,
    val more: Boolean = false,
    val changes: List<Change> = emptyList(),
)

@Serializable
data class FileVersion(val id: Long, val rev: Long = 0, val size: Long = 0, val ts: Long = 0)

@Serializable
data class VersionsResponse(val versions: List<FileVersion> = emptyList())

@Serializable
data class TrashEntry(
    val id: Long,
    val path: String = "",
    val size: Long = 0,
    @SerialName("is_dir") val isDir: Boolean = false,
    val ts: Long = 0,
)

@Serializable
data class TrashResponse(val trash: List<TrashEntry> = emptyList())

/** Who a space is shared with (`GET /v1/files/{space}/members`). Members are SCOPES, not people; the owner only sees this list. */
@Serializable
data class Member(
    val member: String,
    val role: String = "read",
    @SerialName("granted_by") val grantedBy: String = "",
    val ts: Long = 0,
)

@Serializable
data class MembersResponse(val owner: String = "", val members: List<Member> = emptyList())

/** The stored result of an operation (`GET /v1/files/{space}/ops/{op_id}`, 200). */
@Serializable
data class OpRecord(
    @SerialName("op_id") val opId: String,
    val kind: String = "",
    val item: String? = null,
    @SerialName("content_rev") val contentRev: Long? = null,
    @SerialName("place_rev") val placeRev: Long? = null,
    val hash: String? = null,
    val deleted: Boolean = false,
    val ts: Long = 0,
)

/** The answer to "was this operation applied?" (spec 994). [Expired] is NOT "no": the answer is lost and a person decides. */
sealed interface OpStatus {
    data class Applied(val record: OpRecord) : OpStatus
    /** Never applied, as far as the stored results go. Safe to send again with the SAME id and request. */
    data class NotApplied(val floorTs: Long) : OpStatus
    data class Expired(val floorTs: Long) : OpStatus
}

/** The `{"error": {...}}` envelope. `current` is an item for stale/item_mismatch, `{"offset": n}` for `offset`. */
@Serializable
data class ErrorBody(
    val code: String = "",
    val message: String = "",
    val current: JsonObject? = null,
    @SerialName("used_bytes") val usedBytes: Long? = null,
    @SerialName("quota_bytes") val quotaBytes: Long? = null,
    @SerialName("incoming_bytes") val incomingBytes: Long? = null,
    @SerialName("op_result_floor") val opResultFloor: Long? = null,
    @SerialName("retention_days") val retentionDays: Int? = null,
    val epoch: Long? = null,
)

/** A 410 `resync` carries `epoch`, `head`, `cursor` BESIDE `error`. */
@Serializable
data class ErrorEnvelope(
    val error: ErrorBody = ErrorBody(),
    val epoch: Long? = null,
    val head: Long? = null,
    val cursor: String? = null,
)

/** One entry of the `ops` batch response (`{ok, item}` or `{ok:false, status, error}`). */
@Serializable
data class OpResultWire(
    val ok: Boolean = false,
    val item: FileItem? = null,
    val status: Int? = null,
    val error: ErrorBody? = null,
)

@Serializable
data class OpsResponse(val results: List<OpResultWire> = emptyList())

/** `POST /v1/files/{space}/uploads` answer. */
@Serializable
data class UploadHandle(val id: String, val offset: Long = 0)

/** A preview (`GET .../preview`): the server answers with a kind and bytes; a PDF is `client_render` (415) and is drawn by the client. */
data class Preview(val kind: String, val truncated: Boolean, val bytes: ByteArray) {
    override fun equals(other: Any?) = other is Preview && kind == other.kind && truncated == other.truncated && bytes.contentEquals(other.bytes)
    override fun hashCode() = 31 * (31 * kind.hashCode() + truncated.hashCode()) + bytes.contentHashCode()
}

/** A source of a semantic answer: the file (when it is one of ours) and the passage. */
data class AnswerSource(val space: String, val itemId: String?, val path: String, val snippet: String)

/** The answer card of the search screen: a short text and where it comes from. [sources] empty = no answer, show the list only. */
data class SemanticAnswer(val text: String, val sources: List<AnswerSource>, val hits: List<FileItem> = emptyList())
