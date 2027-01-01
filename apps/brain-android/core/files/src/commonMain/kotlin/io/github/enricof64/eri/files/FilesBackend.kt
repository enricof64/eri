// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/** A mutation of the tree, addressed by PATH (the native `ops` route). Rename is a [Move] inside one folder. */
sealed interface FileOp {
    /** Client-chosen UUID, stored by the server with the result: a retry of the SAME request returns it. */
    val opId: String

    data class Mkdir(override val opId: String, val path: String) : FileOp
    data class Move(
        override val opId: String,
        val from: String,
        val to: String,
        val replace: Boolean = false,
        val baseContentRev: Long? = null,
        val basePlaceRev: Long? = null,
        val expectedItem: String? = null,
    ) : FileOp
    /** A folder with children needs [baseDirRev] (428 `dir_rev_required` otherwise). */
    data class Delete(
        override val opId: String,
        val path: String,
        val baseContentRev: Long? = null,
        val basePlaceRev: Long? = null,
        val baseDirRev: Long? = null,
        val expectedItem: String? = null,
    ) : FileOp
    data class RestoreTrash(override val opId: String, val trashId: Long) : FileOp
}

/** One answer of a batch: the new item, or the error of THAT operation (the others stand). */
sealed interface OpOutcome {
    data class Done(val item: FileItem) : OpOutcome
    data class Failed(val error: FilesError) : OpOutcome
}

/**
 * What an upload sends. Every field is part of the request fingerprint of [opId]: the same id with another path, size or hash is
 * 409 `op_id_reused`, so a queue persists ALL of them before the first request and never edits them.
 */
@kotlinx.serialization.Serializable
data class UploadRequest(
    val opId: String,
    val path: String,
    val size: Long,
    /** BLAKE3 hex, optional (no Kotlin hasher in common). When given the server verifies it. */
    val hash: String? = null,
    val createOnly: Boolean = false,
    val baseContentRev: Long? = null,
    val basePlaceRev: Long? = null,
)

/** Where the app's calls go. Everything suspends; failures are [FilesError]. A backend states what it can do in [capabilities]. */
interface FilesBackend {
    val capabilities: Capabilities

    // ---- browse (BROWSE) ----
    suspend fun spaces(): List<Space>
    /** One page of [parent] (null = the space root). [after] is the previous page's `next`. */
    suspend fun listFolder(space: String, parent: String? = null, after: String? = null, limit: Int = 500): FolderPage
    suspend fun item(space: String, id: String): FileItem

    // ---- read (READ, THUMBNAILS, PREVIEW) ----
    /** [length] null = to the end. Callers read in chunks; streaming types come with the HTTP client (S1). */
    suspend fun readContent(space: String, id: String, offset: Long = 0, length: Long? = null): ByteArray
    /**
     * A piece of the revision [etag] of an item, for a download made in pieces. An answer that belongs to ANOTHER revision (the file was
     * replaced between two pieces) is [FilesError.Stale], never mixed in. A backend that cannot tell just reads the range.
     */
    suspend fun readContentOf(space: String, id: String, etag: String, offset: Long, length: Long?): ByteArray = readContent(space, id, offset, length)
    suspend fun thumbnail(space: String, id: String, size: Int): ByteArray
    suspend fun preview(space: String, id: String): Preview

    /**
     * The page-for-page PDF of an office file, made by the server's document editor (spec 1015), or null when there is none: the editor
     * is off or slow, the file too big, the answer not a PDF. Null always means "use [preview]'s text". A backend without the route keeps the default.
     */
    suspend fun officePdf(space: String, id: String): ByteArray? = null

    // ---- search (NAME_SEARCH) ----
    /** Filename search across [space] or, when null, every space the caller reads. */
    suspend fun searchNames(query: String, space: String? = null, limit: Int = 50): List<FileItem>

    /** SEMANTIC_SEARCH: search by meaning and an answer with its sources. The native server has no such route (GAPS): a composed backend calls the Brain. */
    suspend fun ask(query: String, space: String? = null): SemanticAnswer

    // ---- write (WRITE) ----
    suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome>

    // ---- resumable uploads (WRITE + RESUMABLE_UPLOAD) ----
    suspend fun openUpload(space: String, request: UploadRequest): UploadHandle
    /** Bytes the server holds (`HEAD`). [FilesError.NotFound] when the session is gone: ask [opStatus] BEFORE reopening. */
    suspend fun uploadOffset(space: String, uploadId: String): Long
    /** Append at [offset] (must equal the stored length: otherwise [FilesError.OffsetMismatch] with the real one). Returns the new offset. */
    suspend fun appendUpload(space: String, uploadId: String, offset: Long, bytes: ByteArray): Long
    suspend fun commitUpload(space: String, uploadId: String): FileItem
    suspend fun abortUpload(space: String, uploadId: String)

    // ---- unknown outcomes (OP_LOOKUP) ----
    suspend fun opStatus(space: String, opId: String, sentAtSec: Long? = null, epoch: Long? = null): OpStatus

    // ---- journal (TWO_WAY_SYNC) ----
    suspend fun changes(space: String, cursor: String? = null, limit: Int = 500): ChangesPage

    // ---- versions and trash (VERSIONS, TRASH) ----
    suspend fun versions(space: String, id: String): List<FileVersion>
    suspend fun restoreVersion(space: String, versionId: Long): FileItem
    suspend fun trash(space: String): List<TrashEntry>

    // ---- sharing (SHARE_WITH_PEOPLE; the owner only) ----
    suspend fun members(space: String): MembersResponse
    suspend fun setMember(space: String, member: String, role: SpaceRole)
    suspend fun removeMember(space: String, member: String)

    // ---- more than the contract of S1/S2 (defaults: not supported, the capability is absent) ----
    /** Asks the server what it can do right now, for the capabilities that are not constant (SHARE_FOLDER). Never throws; an unknown answer changes nothing. */
    suspend fun refreshCapabilities() {}

    /** TRASH_PURGE: [id] null empties the trash of [space]. */
    suspend fun purgeTrash(space: String, id: Long? = null): Unit = throw FilesError.Unsupported("deleting from the trash for good")

    // ---- folders shared with the caller (SHARE_FOLDER) ----
    /** `GET /v1/files/shared`, the `with_me` half: the folders other people shared with the caller, each a root to browse by its item id. */
    suspend fun sharedWithMe(): List<SharedFolder> = throw FilesError.Unsupported("folders shared with you")

    // ---- sharing ONE folder (SHARE_FOLDER; the owner of the space only) ----
    suspend fun folderMembers(space: String, folderId: String): FolderMembers = throw FilesError.Unsupported("folder sharing")
    suspend fun setFolderMember(space: String, folderId: String, member: String, role: SpaceRole): Unit = throw FilesError.Unsupported("folder sharing")
    suspend fun removeFolderMember(space: String, folderId: String, member: String): Unit = throw FilesError.Unsupported("folder sharing")

    // ---- links in a project folder and favourites (FOLDER_LINKS, SPEC 1012) ----
    /** The links of the project folder [folderId], each resolved for the caller (`state` ok or unavailable). */
    suspend fun folderLinks(space: String, folderId: String): LinksResponse = throw FilesError.Unsupported("folder links")
    /** A link from [folderId] to the folder [target] of [targetSpace]. [allowShared]: the person confirmed that the target is shared with them, not theirs. */
    suspend fun addFolderLink(space: String, folderId: String, targetSpace: String, target: String, label: String? = null, allowShared: Boolean = false): FolderLink =
        throw FilesError.Unsupported("folder links")
    suspend fun removeFolderLink(space: String, folderId: String, linkId: Long): Unit = throw FilesError.Unsupported("folder links")
    suspend fun favourites(): List<FavouriteFolder> = throw FilesError.Unsupported("favourites")
    suspend fun addFavourite(space: String, folderId: String, label: String? = null): FavouriteFolder = throw FilesError.Unsupported("favourites")
    suspend fun removeFavourite(id: Long): Unit = throw FilesError.Unsupported("favourites")

    // ---- sharing with an answer, and the person's devices (INVITATIONS) ----
    /** `GET /v1/files/invitations`: the offers waiting for the caller's answer and the ones the caller made. */
    suspend fun invitations(): InvitationsResponse = throw FilesError.Unsupported("invitations")
    /** `POST /v1/files/{space}/invitations`: offer the space (or the folder [folderId]) to [member]. Nothing is granted until they accept. */
    suspend fun offerShare(space: String, member: String, role: SpaceRole, folderId: String? = null): Unit = throw FilesError.Unsupported("invitations")
    /** Answer an offer made to the caller: accept or decline. A 404 means it is already answered, withdrawn or expired. */
    suspend fun answerInvitation(id: Long, accept: Boolean): Unit = throw FilesError.Unsupported("invitations")
    /** Withdraw an offer nobody has answered yet. */
    suspend fun withdrawInvitation(id: Long): Unit = throw FilesError.Unsupported("invitations")
    /** `GET /v1/files/devices`: the caller's own devices. */
    suspend fun devices(): List<DeviceInfo> = throw FilesError.Unsupported("devices")
    suspend fun revokeDevice(id: Long): Unit = throw FilesError.Unsupported("devices")
    // ---- public links (EXTERNAL_LINKS; `/v1/share-links`, a person who manages the space creates, see ShareLinks.kt) ----
    /** The links of the caller and of the spaces the caller manages, newest first. Never cached: a link list is always the live one. */
    suspend fun shareLinks(): List<ShareLink> = throw FilesError.Unsupported("public links")
    /** [items] are item ids of [space]. A null password has the server generate one (in the answer, once). */
    suspend fun createShareLink(space: String, items: List<String>, options: ShareOptions): CreatedShare = throw FilesError.Unsupported("public links")
    /** Any of: a new expiry ([days] from now), a new generated password. At least one. */
    suspend fun updateShareLink(id: String, days: Int? = null, regeneratePassword: Boolean = false): ShareLink = throw FilesError.Unsupported("public links")
    /** Revokes at once; idempotent. */
    suspend fun revokeShareLink(id: String): ShareLink = throw FilesError.Unsupported("public links")

    /** `GET /v1/share-links/config`: the day range, scan policy and the person's limits. 404 on a server that does not have it. */
    suspend fun shareConfig(): ShareConfig = throw FilesError.Unsupported("public links")

    /** `GET /v1/share-links/settings` (administrator only: 403 for anybody else). */
    suspend fun shareSettings(): ShareSettingsView = throw FilesError.Unsupported("public links")

    /** `PATCH /v1/share-links/settings` with only the fields that change; the answer is the new view. */
    suspend fun patchShareSettings(body: kotlinx.serialization.json.JsonObject): ShareSettingsView = throw FilesError.Unsupported("public links")

    // ---- editing office documents (EDIT_OFFICE; the server's WOPI host, docs/dev/eri-files-wopi.md) ----
    /** `POST /v1/files/{space}/items/{id}/edit-session`. Failures: 415 `unsupported_type`, 413 `too_large`, 403, 404, 503 `editor_unavailable`, 429. Call it again to renew the token. */
    suspend fun editSession(space: String, id: String, mode: EditMode): EditSession = throw FilesError.Unsupported("editing documents")
    /** `POST /v1/files/{space}/office/new`: a blank docx, xlsx or pptx named [name] in the folder [parent] (null = the space root). 409 `name_exists`, never overwrites. */
    suspend fun newOfficeDocument(space: String, name: String, parent: String?): FileItem = throw FilesError.Unsupported("editing documents")

    // ---- document info card ----
    /** `PATCH /v1/files/{space}/docs/{id}` with `tags`: replaces the tags of a file (the person's own correction) and answers with the refreshed item. Needs write access. */
    suspend fun setDocTags(space: String, id: String, tags: List<String>): FileItem = throw FilesError.Unsupported("tags")

    // ---- To sort (`/v1/files/sort`: an inbox of the person's own space, suggestions, a move on their tap) ----
    /** Null when the server does not have the feature (404) or it is switched off. */
    suspend fun sortStatus(): SortStatus? = null
    /** Makes the To sort folder when it does not exist yet and answers like [sortStatus]. */
    suspend fun sortOpen(locale: String? = null): SortStatus = throw FilesError.Unsupported("To sort")
    suspend fun sortSuggest(itemIds: List<String>): List<SortResult> = throw FilesError.Unsupported("To sort")
    /** Moves a file out of To sort. [folderId] null is the root of [space]. A folder other people can see is `confirm_audience` until [confirmAudience] is true. */
    suspend fun sortMove(itemId: String, space: String, folderId: String?, confirmAudience: Boolean = false): FileItem = throw FilesError.Unsupported("To sort")
}

/**
 * Enforces [Capability] in ONE place: a call whose capability the wrapped backend lacks fails with
 * [FilesError.CapabilityMissing] before it reaches it. The UI hides the action by [FilesGate]; this is the safety net.
 */
class GatedBackend(private val inner: FilesBackend) : FilesBackend {
    override val capabilities: Capabilities get() = inner.capabilities
    private fun need(vararg c: Capability) {
        c.firstOrNull { it !in inner.capabilities }?.let { throw FilesError.CapabilityMissing(it) }
    }

    override suspend fun spaces() = inner.spaces()
    override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage {
        need(Capability.BROWSE); return inner.listFolder(space, parent, after, limit.coerceIn(1, inner.capabilities.limits.maxPageSize))
    }
    override suspend fun item(space: String, id: String): FileItem { need(Capability.BROWSE); return inner.item(space, id) }
    override suspend fun readContent(space: String, id: String, offset: Long, length: Long?): ByteArray { need(Capability.READ); return inner.readContent(space, id, offset, length) }
    override suspend fun thumbnail(space: String, id: String, size: Int): ByteArray { need(Capability.THUMBNAILS); return inner.thumbnail(space, id, size) }
    override suspend fun preview(space: String, id: String): Preview { need(Capability.PREVIEW); return inner.preview(space, id) }
    override suspend fun officePdf(space: String, id: String): ByteArray? { need(Capability.PREVIEW); return inner.officePdf(space, id) }
    override suspend fun searchNames(query: String, space: String?, limit: Int): List<FileItem> {
        need(Capability.NAME_SEARCH); return inner.searchNames(query, space, limit.coerceIn(1, inner.capabilities.limits.maxSearchResults))
    }
    override suspend fun ask(query: String, space: String?): SemanticAnswer { need(Capability.SEMANTIC_SEARCH); return inner.ask(query, space) }
    override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> {
        need(Capability.WRITE)
        if (ops.isEmpty() || ops.size > inner.capabilities.limits.maxOpsPerBatch) throw FilesError.BadRequest("bad_request", "1..${inner.capabilities.limits.maxOpsPerBatch} operations per batch")
        return inner.apply(space, ops)
    }
    override suspend fun openUpload(space: String, request: UploadRequest): UploadHandle { need(Capability.WRITE, Capability.RESUMABLE_UPLOAD); return inner.openUpload(space, request) }
    override suspend fun uploadOffset(space: String, uploadId: String): Long { need(Capability.RESUMABLE_UPLOAD); return inner.uploadOffset(space, uploadId) }
    override suspend fun appendUpload(space: String, uploadId: String, offset: Long, bytes: ByteArray): Long { need(Capability.RESUMABLE_UPLOAD); return inner.appendUpload(space, uploadId, offset, bytes) }
    override suspend fun commitUpload(space: String, uploadId: String): FileItem { need(Capability.RESUMABLE_UPLOAD); return inner.commitUpload(space, uploadId) }
    override suspend fun abortUpload(space: String, uploadId: String) { need(Capability.RESUMABLE_UPLOAD); inner.abortUpload(space, uploadId) }
    override suspend fun opStatus(space: String, opId: String, sentAtSec: Long?, epoch: Long?): OpStatus { need(Capability.OP_LOOKUP); return inner.opStatus(space, opId, sentAtSec, epoch) }
    override suspend fun changes(space: String, cursor: String?, limit: Int): ChangesPage { need(Capability.TWO_WAY_SYNC); return inner.changes(space, cursor, limit) }
    override suspend fun versions(space: String, id: String): List<FileVersion> { need(Capability.VERSIONS); return inner.versions(space, id) }
    override suspend fun restoreVersion(space: String, versionId: Long): FileItem { need(Capability.VERSIONS, Capability.WRITE); return inner.restoreVersion(space, versionId) }
    override suspend fun trash(space: String): List<TrashEntry> { need(Capability.TRASH); return inner.trash(space) }
    override suspend fun members(space: String): MembersResponse { need(Capability.SHARE_WITH_PEOPLE); return inner.members(space) }
    override suspend fun setMember(space: String, member: String, role: SpaceRole) { need(Capability.SHARE_WITH_PEOPLE); inner.setMember(space, member, role) }
    override suspend fun removeMember(space: String, member: String) { need(Capability.SHARE_WITH_PEOPLE); inner.removeMember(space, member) }
    override suspend fun refreshCapabilities() = inner.refreshCapabilities()
    override suspend fun purgeTrash(space: String, id: Long?) { need(Capability.TRASH, Capability.TRASH_PURGE); inner.purgeTrash(space, id) }
    override suspend fun sharedWithMe(): List<SharedFolder> { need(Capability.SHARE_FOLDER); return inner.sharedWithMe() }
    override suspend fun folderMembers(space: String, folderId: String): FolderMembers { need(Capability.SHARE_FOLDER); return inner.folderMembers(space, folderId) }
    override suspend fun setFolderMember(space: String, folderId: String, member: String, role: SpaceRole) { need(Capability.SHARE_FOLDER); inner.setFolderMember(space, folderId, member, role) }
    override suspend fun removeFolderMember(space: String, folderId: String, member: String) { need(Capability.SHARE_FOLDER); inner.removeFolderMember(space, folderId, member) }
    override suspend fun editSession(space: String, id: String, mode: EditMode): EditSession {
        need(Capability.EDIT_OFFICE, if (mode == EditMode.EDIT) Capability.WRITE else Capability.READ); return inner.editSession(space, id, mode)
    }
    override suspend fun newOfficeDocument(space: String, name: String, parent: String?): FileItem { need(Capability.EDIT_OFFICE, Capability.WRITE); return inner.newOfficeDocument(space, name, parent) }
    override suspend fun setDocTags(space: String, id: String, tags: List<String>): FileItem { need(Capability.WRITE); return inner.setDocTags(space, id, tags) }
    override suspend fun sortStatus(): SortStatus? = inner.sortStatus()
    override suspend fun sortOpen(locale: String?): SortStatus { need(Capability.WRITE); return inner.sortOpen(locale) }
    override suspend fun sortSuggest(itemIds: List<String>): List<SortResult> = inner.sortSuggest(itemIds)
    override suspend fun sortMove(itemId: String, space: String, folderId: String?, confirmAudience: Boolean): FileItem { need(Capability.WRITE); return inner.sortMove(itemId, space, folderId, confirmAudience) }
    override suspend fun invitations(): InvitationsResponse { need(Capability.INVITATIONS); return inner.invitations() }
    override suspend fun offerShare(space: String, member: String, role: SpaceRole, folderId: String?) { need(Capability.INVITATIONS); inner.offerShare(space, member, role, folderId) }
    override suspend fun answerInvitation(id: Long, accept: Boolean) { need(Capability.INVITATIONS); inner.answerInvitation(id, accept) }
    override suspend fun withdrawInvitation(id: Long) { need(Capability.INVITATIONS); inner.withdrawInvitation(id) }
    override suspend fun devices(): List<DeviceInfo> { need(Capability.INVITATIONS); return inner.devices() }
    override suspend fun revokeDevice(id: Long) { need(Capability.INVITATIONS); inner.revokeDevice(id) }
    override suspend fun shareLinks(): List<ShareLink> { need(Capability.EXTERNAL_LINKS); return inner.shareLinks() }
    override suspend fun createShareLink(space: String, items: List<String>, options: ShareOptions): CreatedShare { need(Capability.EXTERNAL_LINKS); return inner.createShareLink(space, items, options) }
    override suspend fun updateShareLink(id: String, days: Int?, regeneratePassword: Boolean): ShareLink { need(Capability.EXTERNAL_LINKS); return inner.updateShareLink(id, days, regeneratePassword) }
    override suspend fun revokeShareLink(id: String): ShareLink { need(Capability.EXTERNAL_LINKS); return inner.revokeShareLink(id) }
    override suspend fun shareConfig(): ShareConfig { need(Capability.EXTERNAL_LINKS); return inner.shareConfig() }
    override suspend fun shareSettings(): ShareSettingsView { need(Capability.EXTERNAL_LINKS); return inner.shareSettings() }
    override suspend fun patchShareSettings(body: kotlinx.serialization.json.JsonObject): ShareSettingsView { need(Capability.EXTERNAL_LINKS); return inner.patchShareSettings(body) }
}
