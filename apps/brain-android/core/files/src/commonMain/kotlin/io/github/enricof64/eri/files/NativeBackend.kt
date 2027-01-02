// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.plugins.timeout
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.head
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import io.ktor.http.encodeURLPathPart
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonObject

/**
 * The ERI Files server (`/v1/files`, SPEC 991-994) as a [FilesBackend]: the read path (S1) and the write path (S2).
 *
 * Authentication is the profile's token (`sbmcp_...` with the `files` capability, or an `erif_...` device token), sent as a
 * bearer. [baseUrl] is the address of the files server as the phone reaches it; the profile has no such field yet (see
 * docs/dev/eri-files-app.md, "What S1 needs from the owner").
 *
 * What is NOT here yet answers [FilesError.Unsupported] and is NOT in [capabilities], so the UI never offers it: the journal
 * (sync) and members (S5). Nothing is faked. Paths are those of a person who has the space; `root=` paths come with S5.
 */
class NativeBackend(
    baseUrl: String,
    private val token: suspend () -> String,
    private val http: HttpClient,
    /** Called when the server says 401 to a request: the app drops its session so that the next call mints a new one. */
    private val onUnauthorized: (() -> Unit)? = null,
) : FilesBackend {
    private val base = baseUrl.trimEnd('/') + "/v1/files"
    /** The public-link routes are NOT under `/v1/files`. */
    private val shareBase = baseUrl.trimEnd('/') + "/v1/share-links"

    /** SHARE_FOLDER is learned, not assumed: the server has the folder routes only when its switch is on ([refreshCapabilities]). */
    @kotlin.concurrent.Volatile private var folderSharing = false
    /** EXTERNAL_LINKS the same way: `/v1/share-links` answers 404 while the server's public-links switch is off. */
    @kotlin.concurrent.Volatile private var publicLinks = false

    /** INVITATIONS is learned the same way: a server older than schema v8 has no `/invitations`. */
    @kotlin.concurrent.Volatile private var invitationsRoute = false

    /** FOLDER_LINKS is learned from `GET /favourites` (404 while the server's switch is off). */
    @kotlin.concurrent.Volatile private var folderLinksRoute = false

    /** EDIT_OFFICE is learned from `capabilities.edit_office` of `GET /spaces` (the host is off unless the operator switched it on). */
    @kotlin.concurrent.Volatile private var officeEditing = false

    override val capabilities: Capabilities
        get() {
            var set = WRITE_PATH.supported
            if (officeEditing) set = set + Capability.EDIT_OFFICE
            if (folderSharing) set = set + Capability.SHARE_FOLDER
            if (invitationsRoute) set = set + Capability.INVITATIONS
            if (folderLinksRoute) set = set + Capability.FOLDER_LINKS
            if (publicLinks) set = set + Capability.EXTERNAL_LINKS
            return if (set == WRITE_PATH.supported) WRITE_PATH else Capabilities(set, WRITE_PATH.limits)
        }

    // ---- browse ----
    override suspend fun spaces(): List<Space> {
        val r = decode(get("$base/spaces") { listTimeout() }, SpacesResponse.serializer())
        r.capabilities?.let { officeEditing = it.editOffice }
        return r.spaces
    }

    override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage =
        decode(get("$base/${seg(space)}/tree") {
            listTimeout()
            if (parent != null) parameter("parent", parent)
            if (!after.isNullOrEmpty()) parameter("after", after)
            parameter("limit", limit)
        }, FolderPage.serializer())

    override suspend fun item(space: String, id: String): FileItem =
        decode(get("$base/${seg(space)}/items/${seg(id)}"), FileItem.serializer())

    override suspend fun setDocTags(space: String, id: String, tags: List<String>): FileItem {
        val t = token()
        val body = kotlinx.serialization.json.buildJsonObject {
            put("tags", kotlinx.serialization.json.JsonArray(tags.map { kotlinx.serialization.json.JsonPrimitive(it) }))
        }
        val r = call {
            http.patch("$base/${seg(space)}/docs/${seg(id)}") {
                bearerAuth(t)
                contentType(ContentType.Application.Json)
                setBody(FilesJson.encodeToString(JsonObject.serializer(), body))
            }
        }
        return decode(r, FileItem.serializer())
    }

    // ---- read ----
    override suspend fun readContent(space: String, id: String, offset: Long, length: Long?): ByteArray {
        val range = when {
            length != null -> "bytes=$offset-${offset + length - 1}"
            offset > 0 -> "bytes=$offset-"
            else -> null
        }
        return bytes(get("$base/${seg(space)}/items/${seg(id)}/content") { if (range != null) header(HttpHeaders.Range, range) })
    }

    override suspend fun readContentOf(space: String, id: String, etag: String, offset: Long, length: Long?): ByteArray {
        val range = when {
            length != null -> "bytes=$offset-${offset + length - 1}"
            offset > 0 -> "bytes=$offset-"
            else -> null
        }
        val r = get("$base/${seg(space)}/items/${seg(id)}/content") { if (range != null) header(HttpHeaders.Range, range) }
        if (r.status.isSuccess() && ContentRevision.differs(etag, r.headers[HttpHeaders.ETag])) throw FilesError.Stale(null, "the file changed while it was downloaded")
        return bytes(r)
    }

    override suspend fun thumbnail(space: String, id: String, size: Int): ByteArray {
        val s = capabilities.limits.thumbnailSizes.let { sizes -> sizes.firstOrNull { it >= size } ?: sizes.last() }
        return bytes(get("$base/${seg(space)}/items/${seg(id)}/thumb") { parameter("size", s) })
    }

    /** A PDF answers 415 `client_render` (thrown as [FilesError.ClientRender]): the caller reads the content and draws it. */
    override suspend fun preview(space: String, id: String): Preview {
        val r = call { get("$base/${seg(space)}/items/${seg(id)}/preview") }
        if (!r.status.isSuccess()) throw fail(r)
        val kind = r.headers["X-Preview-Kind"].orEmpty()
        val truncated = r.headers["X-Preview-Truncated"] == "1"
        return Preview(kind, truncated, runCatching { r.bodyAsBytes() }.getOrElse { throw network(it) })
    }

    /** `?format=pdf` (spec 1015): any answer but a PDF (415 off or not office, 413 big, 502/503 editor trouble) is null; a dropped connection is still an error. */
    override suspend fun officePdf(space: String, id: String): ByteArray? {
        val r = call { get("$base/${seg(space)}/items/${seg(id)}/preview") { parameter("format", "pdf") } }
        if (!r.status.isSuccess() || r.headers["X-Preview-Kind"] != "office-pdf") return null
        val b = runCatching { r.bodyAsBytes() }.getOrElse { throw network(it) }
        return if (OfficePdf.looksLikePdf(b)) b else null
    }

    // ---- search ----
    override suspend fun searchNames(query: String, space: String?, limit: Int): List<FileItem> =
        decode(get("$base/search") {
            parameter("q", query)
            if (space != null) parameter("space", space)
            parameter("limit", limit)
        }, SearchResponse.serializer()).items

    override suspend fun ask(query: String, space: String?): SemanticAnswer =
        throw FilesError.CapabilityMissing(Capability.SEMANTIC_SEARCH)

    // ---- versions, trash (read only in S1) ----
    override suspend fun versions(space: String, id: String): List<FileVersion> =
        decode(get("$base/${seg(space)}/items/${seg(id)}/versions"), VersionsResponse.serializer()).versions

    override suspend fun trash(space: String): List<TrashEntry> =
        decode(get("$base/${seg(space)}/trash"), TrashResponse.serializer()).trash

    // ---- writes (S2) ----
    override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> {
        val r = decode(post("$base/${seg(space)}/ops", OpsWire.batch(ops)), OpsResponse.serializer())
        // one answer per operation, in order: anything else is not an answer we can pair with what we asked
        if (r.results.size != ops.size) throw FilesError.Decode("${r.results.size} results for ${ops.size} operations")
        return r.results.map { w ->
            when {
                w.ok && w.item != null -> OpOutcome.Done(w.item)
                w.ok -> OpOutcome.Failed(FilesError.Decode("an operation without its item"))
                else -> OpOutcome.Failed(FilesError.from(w.status ?: 500, w.error ?: ErrorBody()))
            }
        }
    }

    override suspend fun openUpload(space: String, request: UploadRequest): UploadHandle =
        decode(post("$base/${seg(space)}/uploads", OpsWire.openUpload(request)), UploadHandle.serializer())

    override suspend fun uploadOffset(space: String, uploadId: String): Long {
        val t = token()
        return offsetOf(call { http.head("$base/${seg(space)}/uploads/${seg(uploadId)}") { bearerAuth(t) } })
    }

    override suspend fun appendUpload(space: String, uploadId: String, offset: Long, bytes: ByteArray): Long {
        val t = token()
        return offsetOf(call {
            http.patch("$base/${seg(space)}/uploads/${seg(uploadId)}") {
                bearerAuth(t)
                header("Upload-Offset", offset.toString())
                contentType(ContentType.Application.OctetStream)
                setBody(bytes)
            }
        })
    }

    override suspend fun commitUpload(space: String, uploadId: String): FileItem =
        decode(post("$base/${seg(space)}/uploads/${seg(uploadId)}/commit", null), FileItem.serializer())

    override suspend fun abortUpload(space: String, uploadId: String) {
        val t = token()
        val r = call { http.delete("$base/${seg(space)}/uploads/${seg(uploadId)}") { bearerAuth(t) } }
        if (!r.status.isSuccess()) throw fail(r)
    }

    /**
     * `GET /ops/{op_id}`. The answer to "was it applied?" has THREE outcomes and only an explicit one may be read as "no":
     * 200 = applied; 404 `unknown_op` = never applied; 404 `op_expired` = unknown (older than the stored results). Anything else
     * (a bare 404, another code, no floor) is an error, never "not applied": that guess would send a second copy of a file.
     */
    override suspend fun opStatus(space: String, opId: String, sentAtSec: Long?, epoch: Long?): OpStatus {
        val r = get("$base/${seg(space)}/ops/${seg(opId)}") {
            if (sentAtSec != null) parameter("sent", sentAtSec)
            if (epoch != null) parameter("epoch", epoch)
        }
        if (r.status.isSuccess()) return OpStatus.Applied(decode(r, OpRecord.serializer()))
        val text = runCatching { r.bodyAsText() }.getOrNull()
        if (r.status.value == 404) {
            val e = text?.let { runCatching { FilesJson.decodeFromString(ErrorEnvelope.serializer(), it).error }.getOrNull() }
            val floor = e?.opResultFloor ?: r.headers["X-Op-Floor"]?.toLongOrNull()
            if (floor != null) when (e?.code) {
                "unknown_op" -> return OpStatus.NotApplied(floor)
                "op_expired" -> return OpStatus.Expired(floor)
            }
        }
        if (r.status.value == 401) onUnauthorized?.invoke()
        throw FilesError.fromHttp(r.status.value, text)
    }

    override suspend fun restoreVersion(space: String, versionId: Long): FileItem =
        decode(post("$base/${seg(space)}/versions/$versionId/restore", null), FileItem.serializer())

    // ---- not yet ----
    override suspend fun changes(space: String, cursor: String?, limit: Int): ChangesPage = later("the journal", "the sync step")
    override suspend fun members(space: String): MembersResponse = later("members", "S5")
    override suspend fun setMember(space: String, member: String, role: SpaceRole) = later("members", "S5")
    override suspend fun removeMember(space: String, member: String) = later("members", "S5")

    // ---- sharing one folder (S3; routes of the folder-sharing plan, docs/dev/eri-files-folder-sharing.md) ----
    /**
     * `GET /v1/files/shared`: 200 = the server shares folders; 404 = its switch is off (the routes do not exist); anything else
     * (no network, 5xx, 401) says nothing and leaves the last answer as it was, so a bad moment never hides or invents the feature.
     */
    override suspend fun refreshCapabilities() {
        // the spaces answer states `edit_office`; a failure says nothing (the last answer stays), and the probes below still run
        try {
            val sp = get("$base/spaces")
            if (sp.status.isSuccess()) FilesJson.decodeFromString(SpacesResponse.serializer(), sp.bodyAsText()).capabilities?.let { officeEditing = it.editOffice }
        } catch (e: CancellationException) { throw e } catch (e: Exception) { /* keep the last answer */ }
        val fav = try { get("$base/favourites").status.value } catch (e: CancellationException) { throw e } catch (e: Exception) { return }
        when (fav) { 200 -> folderLinksRoute = true; 404 -> folderLinksRoute = false }
        // the inbox route: 200 = this server has offers (and per-person devices); 404 = an older one. Anything else says nothing.
        val inv = try { get("$base/invitations").status.value } catch (e: CancellationException) { throw e } catch (e: Exception) { return }
        when (inv) { 200 -> invitationsRoute = true; 404 -> invitationsRoute = false }
        val code = try { get("$base/shared").status.value } catch (e: CancellationException) { throw e } catch (e: Exception) { return }
        when (code) { 200 -> folderSharing = true; 404 -> folderSharing = false }
        // independent of the folder probe: the two switches are separate on the server
        val links = try { get(shareBase).status.value } catch (e: CancellationException) { throw e } catch (e: Exception) { return }
        when (links) { 200 -> publicLinks = true; 404 -> publicLinks = false }
    }

    // ---- public links ----
    override suspend fun shareLinks(): List<ShareLink> = decode(get(shareBase), ShareLinksResponse.serializer()).shares

    override suspend fun createShareLink(space: String, items: List<String>, options: ShareOptions): CreatedShare =
        decode(post(shareBase, ShareWire.create(space, items, options)), CreatedShare.serializer())

    override suspend fun updateShareLink(id: String, days: Int?, regeneratePassword: Boolean): ShareLink {
        val t = token()
        val r = call {
            http.patch("$shareBase/${seg(id)}") {
                bearerAuth(t)
                contentType(ContentType.Application.Json)
                setBody(FilesJson.encodeToString(JsonObject.serializer(), ShareWire.update(days, regeneratePassword)))
            }
        }
        return decode(r, ShareLink.serializer())
    }

    override suspend fun revokeShareLink(id: String): ShareLink {
        val t = token()
        return decode(call { http.delete("$shareBase/${seg(id)}") { bearerAuth(t) } }, ShareLink.serializer())
    }

    override suspend fun shareConfig(): ShareConfig = decode(get("$shareBase/config"), ShareConfig.serializer())

    override suspend fun shareSettings(): ShareSettingsView = decode(get("$shareBase/settings"), ShareSettingsView.serializer())

    override suspend fun patchShareSettings(body: JsonObject): ShareSettingsView {
        val t = token()
        val r = call {
            http.patch("$shareBase/settings") {
                bearerAuth(t)
                contentType(ContentType.Application.Json)
                setBody(FilesJson.encodeToString(JsonObject.serializer(), body))
            }
        }
        return decode(r, ShareSettingsView.serializer())
    }

    // ---- editing office documents ----
    override suspend fun editSession(space: String, id: String, mode: EditMode): EditSession =
        decode(post("$base/${seg(space)}/items/${seg(id)}/edit-session", kotlinx.serialization.json.buildJsonObject { put("mode", kotlinx.serialization.json.JsonPrimitive(mode.wire)) }), EditSession.serializer())

    override suspend fun newOfficeDocument(space: String, name: String, parent: String?): FileItem {
        val body = kotlinx.serialization.json.buildJsonObject {
            put("name", kotlinx.serialization.json.JsonPrimitive(name))
            if (parent != null) put("parent", kotlinx.serialization.json.JsonPrimitive(parent))
        }
        return decode(post("$base/${seg(space)}/office/new", body), FileItem.serializer())
    }

    // ---- To sort ----
    override suspend fun sortStatus(): SortStatus? {
        val r = get("$base/sort")
        if (r.status.value == 404) return null
        return decode(r, SortStatus.serializer())
    }

    override suspend fun sortOpen(locale: String?): SortStatus =
        decode(post("$base/sort/open", kotlinx.serialization.json.buildJsonObject { if (locale != null) put("locale", kotlinx.serialization.json.JsonPrimitive(locale)) }), SortStatus.serializer())

    override suspend fun sortSuggest(itemIds: List<String>): List<SortResult> {
        val body = kotlinx.serialization.json.buildJsonObject {
            put("item_ids", kotlinx.serialization.json.JsonArray(itemIds.map { kotlinx.serialization.json.JsonPrimitive(it) }))
        }
        return decode(post("$base/sort/suggest", body), SortResults.serializer()).results
    }

    override suspend fun sortMove(itemId: String, space: String, folderId: String?, confirmAudience: Boolean): FileItem {
        val body = kotlinx.serialization.json.buildJsonObject {
            put("item_id", kotlinx.serialization.json.JsonPrimitive(itemId))
            put("space", kotlinx.serialization.json.JsonPrimitive(space))
            if (folderId != null) put("folder_id", kotlinx.serialization.json.JsonPrimitive(folderId)) else put("path", kotlinx.serialization.json.JsonPrimitive(""))
            if (confirmAudience) put("confirm_audience", kotlinx.serialization.json.JsonPrimitive(true))
        }
        return decode(post("$base/sort/move", body), SortMoved.serializer()).item
    }

    // ---- sharing with an answer, and the person's devices ----
    override suspend fun invitations(): InvitationsResponse =
        decode(get("$base/invitations"), InvitationsResponse.serializer())

    override suspend fun offerShare(space: String, member: String, role: SpaceRole, folderId: String?) {
        require(role == SpaceRole.READ || role == SpaceRole.WRITE) { "an offer is read or write" }
        val body = kotlinx.serialization.json.buildJsonObject {
            put("member", kotlinx.serialization.json.JsonPrimitive(member))
            put("role", kotlinx.serialization.json.JsonPrimitive(role.wire))
            if (folderId != null) put("item", kotlinx.serialization.json.JsonPrimitive(folderId))
        }
        val r = post("$base/${seg(space)}/invitations", body)
        if (!r.status.isSuccess()) throw fail(r)
    }

    override suspend fun answerInvitation(id: Long, accept: Boolean) {
        val r = post("$base/invitations/$id/${if (accept) "accept" else "decline"}", null)
        if (!r.status.isSuccess()) throw fail(r)
    }

    override suspend fun withdrawInvitation(id: Long) {
        val t = token()
        val r = call { http.delete("$base/invitations/$id") { bearerAuth(t) } }
        if (!r.status.isSuccess()) throw fail(r)
    }

    override suspend fun devices(): List<DeviceInfo> =
        decode(get("$base/devices"), DevicesResponse.serializer()).devices

    override suspend fun revokeDevice(id: Long) {
        val t = token()
        val r = call { http.delete("$base/devices/$id") { bearerAuth(t) } }
        if (!r.status.isSuccess()) throw fail(r)
    }

    // ---- links in a project folder and favourites (SPEC 1012) ----
    override suspend fun folderLinks(space: String, folderId: String): LinksResponse =
        decode(get("$base/${seg(space)}/items/${seg(folderId)}/links"), LinksResponse.serializer())

    override suspend fun addFolderLink(space: String, folderId: String, targetSpace: String, target: String, label: String?, allowShared: Boolean): FolderLink {
        val t = token()
        val body = kotlinx.serialization.json.buildJsonObject {
            put("target_space", kotlinx.serialization.json.JsonPrimitive(targetSpace))
            put("target", kotlinx.serialization.json.JsonPrimitive(target))
            if (!label.isNullOrBlank()) put("label", kotlinx.serialization.json.JsonPrimitive(label))
            if (allowShared) put("allow_shared", kotlinx.serialization.json.JsonPrimitive(true))
        }
        val r = call {
            http.post("$base/${seg(space)}/items/${seg(folderId)}/links") {
                bearerAuth(t); contentType(ContentType.Application.Json); setBody(FilesJson.encodeToString(JsonObject.serializer(), body))
            }
        }
        return decode(r, FolderLink.serializer())
    }

    override suspend fun removeFolderLink(space: String, folderId: String, linkId: Long) {
        val t = token()
        val r = call { http.delete("$base/${seg(space)}/items/${seg(folderId)}/links/$linkId") { bearerAuth(t) } }
        if (!r.status.isSuccess()) throw fail(r)
    }

    override suspend fun favourites(): List<FavouriteFolder> = decode(get("$base/favourites"), FavouritesResponse.serializer()).favourites

    override suspend fun addFavourite(space: String, folderId: String, label: String?): FavouriteFolder {
        val t = token()
        val body = kotlinx.serialization.json.buildJsonObject {
            put("space", kotlinx.serialization.json.JsonPrimitive(space))
            put("id", kotlinx.serialization.json.JsonPrimitive(folderId))
            if (!label.isNullOrBlank()) put("label", kotlinx.serialization.json.JsonPrimitive(label))
        }
        val r = call {
            http.put("$base/favourites") {
                bearerAuth(t); contentType(ContentType.Application.Json); setBody(FilesJson.encodeToString(JsonObject.serializer(), body))
            }
        }
        return decode(r, FavouriteFolder.serializer())
    }

    override suspend fun removeFavourite(id: Long) {
        val t = token()
        val r = call { http.delete("$base/favourites/$id") { bearerAuth(t) } }
        if (!r.status.isSuccess()) throw fail(r)
    }

    override suspend fun sharedWithMe(): List<SharedFolder> =
        decode(get("$base/shared"), SharedResponse.serializer()).withMe

    override suspend fun folderMembers(space: String, folderId: String): FolderMembers =
        decode(get("$base/${seg(space)}/items/${seg(folderId)}/members"), FolderMembers.serializer())

    override suspend fun setFolderMember(space: String, folderId: String, member: String, role: SpaceRole) {
        require(role == SpaceRole.READ || role == SpaceRole.WRITE) { "a folder is shared as read or write" }
        val t = token()
        val r = call {
            http.put("$base/${seg(space)}/items/${seg(folderId)}/members/${seg(member)}") {
                bearerAuth(t)
                contentType(ContentType.Application.Json)
                setBody(FilesJson.encodeToString(JsonObject.serializer(), kotlinx.serialization.json.buildJsonObject { put("role", kotlinx.serialization.json.JsonPrimitive(role.wire)) }))
            }
        }
        if (!r.status.isSuccess()) throw fail(r)
    }

    override suspend fun removeFolderMember(space: String, folderId: String, member: String) {
        val t = token()
        val r = call { http.delete("$base/${seg(space)}/items/${seg(folderId)}/members/${seg(member)}") { bearerAuth(t) } }
        if (!r.status.isSuccess()) throw fail(r)
    }

    private fun later(what: String, step: String): Nothing = throw FilesError.Unsupported("$what arrive with $step")

    // ---- plumbing ----
    /** One path segment: ids and space names are plain tokens, but nothing that reaches a URL goes out unescaped. */
    private fun seg(s: String) = s.encodeURLPathPart()

    /**
     * Listings only: the screens show a cached list while they wait, so a server that accepts the connection and never answers must
     * fall back to the offline copy in seconds, not after the client's 90 s. Downloads, uploads and every other call keep the client's limits.
     */
    private fun io.ktor.client.request.HttpRequestBuilder.listTimeout() {
        timeout { connectTimeoutMillis = LIST_TIMEOUT_MS; requestTimeoutMillis = LIST_TIMEOUT_MS; socketTimeoutMillis = LIST_TIMEOUT_MS }
    }

    private suspend fun get(url: String, block: io.ktor.client.request.HttpRequestBuilder.() -> Unit = {}): HttpResponse {
        val t = token()
        return call { http.get(url) { bearerAuth(t); block() } }
    }

    private suspend fun post(url: String, body: JsonObject?): HttpResponse {
        val t = token()
        return call {
            http.post(url) {
                bearerAuth(t)
                if (body != null) { contentType(ContentType.Application.Json); setBody(FilesJson.encodeToString(JsonObject.serializer(), body)) }
            }
        }
    }

    /** The `Upload-Offset` header of a 204 (HEAD and PATCH). A 409 `offset` is thrown by the error mapping with the real offset. */
    private suspend fun offsetOf(r: HttpResponse): Long {
        if (!r.status.isSuccess()) throw fail(r)
        return r.headers["Upload-Offset"]?.toLongOrNull() ?: throw FilesError.Decode("no Upload-Offset in the answer")
    }

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse = try {
        block()
    } catch (e: CancellationException) {
        throw e
    } catch (e: FilesError) {
        throw e
    } catch (e: Exception) {
        throw network(e)
    }

    private fun network(e: Throwable): FilesError {
        val n = e::class.simpleName.orEmpty()
        return if (n.contains("Timeout")) FilesError.Timeout(n, e) else FilesError.Unreachable(n, e)
    }

    private suspend fun fail(r: HttpResponse): FilesError {
        if (r.status.value == 401) onUnauthorized?.invoke()
        return failBody(r)
    }

    private suspend fun failBody(r: HttpResponse): FilesError =
        FilesError.fromHttp(r.status.value, runCatching { r.bodyAsText() }.getOrNull())

    private suspend fun bytes(r: HttpResponse): ByteArray {
        if (!r.status.isSuccess()) throw fail(r)
        return try { r.bodyAsBytes() } catch (e: CancellationException) { throw e } catch (e: Exception) { throw network(e) }
    }

    private suspend fun <T> decode(r: HttpResponse, ser: KSerializer<T>): T {
        if (!r.status.isSuccess()) throw fail(r)
        val text = try { r.bodyAsText() } catch (e: CancellationException) { throw e } catch (e: Exception) { throw network(e) }
        return try { FilesJson.decodeFromString(ser, text) } catch (e: Exception) { throw FilesError.Decode("unreadable answer", e) }
    }

    companion object {
        /** Connect, request and socket limit of a folder or space listing, in milliseconds. */
        const val LIST_TIMEOUT_MS = 15_000L
        private val READ_PATH_SET = setOf(
            Capability.BROWSE, Capability.READ, Capability.THUMBNAILS, Capability.PREVIEW, Capability.NAME_SEARCH,
            Capability.VERSIONS, Capability.TRASH, Capability.LOCKS, Capability.DOCUMENT_METADATA,
        )

        /** What the read path of the server gives (S1). Kept for the demo and for a person with a read-only token. */
        val READ_PATH = Capabilities(READ_PATH_SET)

        /**
         * Read path plus writes, resumable uploads and the operation lookup (S2). No `TWO_WAY_SYNC` (the journal is not wired), no
         * `SHARE_WITH_PEOPLE` (S5), no `root=` paths of a person who sees only a folder (S5).
         */
        val WRITE_PATH = Capabilities(READ_PATH_SET + setOf(Capability.WRITE, Capability.RESUMABLE_UPLOAD, Capability.OP_LOOKUP))
    }
}
