// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.client.statement.bodyAsText
import io.ktor.http.HttpHeaders
import io.ktor.http.isSuccess
import io.ktor.http.encodeURLPathPart
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer

/**
 * The ERI Files server (`/v1/files`, SPEC 991-994) as a [FilesBackend]: the READ PATH of S1.
 *
 * Authentication is the profile's token (`sbmcp_...` with the `files` capability, or an `erif_...` device token), sent as a
 * bearer. [baseUrl] is the address of the files server as the phone reaches it; the profile has no such field yet (see
 * docs/dev/eri-files-app.md, "What S1 needs from the owner").
 *
 * What is NOT here yet answers [FilesError.Unsupported] and is NOT in [capabilities], so the UI never offers it: writes, uploads,
 * the operation lookup and the journal come with S2; members with S5. Nothing is faked.
 */
class NativeBackend(
    baseUrl: String,
    private val token: suspend () -> String,
    private val http: HttpClient,
) : FilesBackend {
    private val base = baseUrl.trimEnd('/') + "/v1/files"

    override val capabilities: Capabilities = READ_PATH

    // ---- browse ----
    override suspend fun spaces(): List<Space> =
        decode(get("$base/spaces"), SpacesResponse.serializer()).spaces

    override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage =
        decode(get("$base/${seg(space)}/tree") {
            if (parent != null) parameter("parent", parent)
            if (!after.isNullOrEmpty()) parameter("after", after)
            parameter("limit", limit)
        }, FolderPage.serializer())

    override suspend fun item(space: String, id: String): FileItem =
        decode(get("$base/${seg(space)}/items/${seg(id)}"), FileItem.serializer())

    // ---- read ----
    override suspend fun readContent(space: String, id: String, offset: Long, length: Long?): ByteArray {
        val range = when {
            length != null -> "bytes=$offset-${offset + length - 1}"
            offset > 0 -> "bytes=$offset-"
            else -> null
        }
        return bytes(get("$base/${seg(space)}/items/${seg(id)}/content") { if (range != null) header(HttpHeaders.Range, range) })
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

    // ---- not in S1 ----
    override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> = later("writes", "S2")
    override suspend fun openUpload(space: String, request: UploadRequest): UploadHandle = later("uploads", "S2")
    override suspend fun uploadOffset(space: String, uploadId: String): Long = later("uploads", "S2")
    override suspend fun appendUpload(space: String, uploadId: String, offset: Long, bytes: ByteArray): Long = later("uploads", "S2")
    override suspend fun commitUpload(space: String, uploadId: String): FileItem = later("uploads", "S2")
    override suspend fun abortUpload(space: String, uploadId: String) = later("uploads", "S2")
    override suspend fun opStatus(space: String, opId: String, sentAtSec: Long?, epoch: Long?): OpStatus = later("the operation lookup", "S2")
    override suspend fun changes(space: String, cursor: String?, limit: Int): ChangesPage = later("the journal", "S2")
    override suspend fun restoreVersion(space: String, versionId: Long): FileItem = later("restoring a version", "S2")
    override suspend fun members(space: String): MembersResponse = later("members", "S5")
    override suspend fun setMember(space: String, member: String, role: SpaceRole) = later("members", "S5")
    override suspend fun removeMember(space: String, member: String) = later("members", "S5")

    private fun later(what: String, step: String): Nothing = throw FilesError.Unsupported("$what arrive with $step")

    // ---- plumbing ----
    /** One path segment: ids and space names are plain tokens, but nothing that reaches a URL goes out unescaped. */
    private fun seg(s: String) = s.encodeURLPathPart()

    private suspend fun get(url: String, block: io.ktor.client.request.HttpRequestBuilder.() -> Unit = {}): HttpResponse {
        val t = token()
        return call { http.get(url) { bearerAuth(t); block() } }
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

    private suspend fun fail(r: HttpResponse): FilesError =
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
        /** What the read path of the server gives today. Writes, uploads, op lookup, journal and sharing are not in it until S2/S5. */
        val READ_PATH = Capabilities(
            setOf(
                Capability.BROWSE, Capability.READ, Capability.THUMBNAILS, Capability.PREVIEW, Capability.NAME_SEARCH,
                Capability.VERSIONS, Capability.TRASH, Capability.LOCKS, Capability.DOCUMENT_METADATA,
            ),
        )
    }
}
