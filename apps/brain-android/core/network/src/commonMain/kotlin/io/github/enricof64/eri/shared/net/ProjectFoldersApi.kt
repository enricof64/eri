// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.FilePreview
import io.github.enricof64.eri.shared.history.FolderListing
import io.github.enricof64.eri.shared.history.FolderScope
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.ProjectFiles
import io.github.enricof64.eri.shared.history.ReindexStatus
import io.github.enricof64.eri.shared.history.SaveToProjectRequest
import io.github.enricof64.eri.shared.history.SaveToProjectResult
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.client.statement.readRawBytes
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer

/**
 * Project folders (SPEC §21.3) for ONE profile: folder picker, the files of a
 * project, preview, index refresh and "save this answer in the project folder".
 * Same host, token and error handling ([BrainApiException]) as [HistoryApi].
 */
class ProjectFoldersApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /** Sub-folders of [path] in [owner]'s account (null = the caller), or a search with [query];
     *  [provider] null = Nextcloud, `local` = the server folders (SPEC §21.10). */
    suspend fun folders(owner: String? = null, path: String? = null, query: String? = null,
                        provider: String? = null): FolderListing =
        get("/v1/history/folders", FolderListing.serializer()) {
            owner?.takeIf { it.isNotBlank() }?.let { parameter("owner", it) }
            provider?.takeIf { it.isNotBlank() && it != KnowledgeFolder.PROVIDER_NEXTCLOUD }?.let { parameter("provider", it) }
            path?.takeIf { it.isNotBlank() }?.let { parameter("path", it) }
            query?.trim()?.takeIf { it.isNotEmpty() }?.let { parameter("q", it) }
        }

    /** A folder ([folder] = index) of a project or a conversation (SPEC §21.11), or a sub-folder [path] of it. */
    suspend fun files(scope: FolderScope, folder: Int? = null, path: String? = null): ProjectFiles =
        get("${base(scope)}/files", ProjectFiles.serializer()) {
            folder?.let { parameter("folder", it) }
            path?.takeIf { it.isNotBlank() }?.let { parameter("path", it) }
        }

    suspend fun files(projectId: String, folder: Int? = null, path: String? = null): ProjectFiles =
        files(FolderScope.project(projectId), folder, path)

    suspend fun preview(scope: FolderScope, path: String, provider: String? = null): FilePreview =
        get("${base(scope)}/files/preview", FilePreview.serializer()) {
            parameter("path", path)
            provider?.takeIf { it.isNotBlank() }?.let { parameter("provider", it) }
        }

    suspend fun preview(projectId: String, path: String, provider: String? = null): FilePreview =
        preview(FolderScope.project(projectId), path, provider)

    /** The file's bytes (≤ 25 MB on the server). */
    suspend fun raw(scope: FolderScope, path: String, provider: String? = null): ByteArray =
        call {
            http.get("$baseUrl${base(scope)}/files/raw") {
                auth(); parameter("path", path)
                provider?.takeIf { it.isNotBlank() }?.let { parameter("provider", it) }
            }
        }.readRawBytes()

    /** Starts "Refresh folder index": 429 `projects.reindex_rate_limited`, 409 `projects.reindex_running`. */
    suspend fun reindex(scope: FolderScope): ReindexStatus =
        post("${base(scope)}/reindex", "{}", ReindexStatus.serializer())

    suspend fun reindexStatus(scope: FolderScope): ReindexStatus =
        get("${base(scope)}/reindex", ReindexStatus.serializer())

    /** `/v1/history/projects/{id}` or `/v1/history/conversations/{id}`. */
    private fun base(scope: FolderScope) = "/v1/history/${scope.collection}/${seg(scope.id)}"

    /** With `dryRun` what would be written (to confirm), otherwise writes it (never overwrites). */
    suspend fun saveToProject(conversationId: String, messageId: String, body: SaveToProjectRequest): SaveToProjectResult =
        post("/v1/history/conversations/${seg(conversationId)}/messages/${seg(messageId)}/save-to-project",
            BrainJson.encodeToString(SaveToProjectRequest.serializer(), body), SaveToProjectResult.serializer())

    private fun seg(s: String) = s.encodeURLPathPart()

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private suspend fun <T> get(path: String, ser: KSerializer<T>, block: HttpRequestBuilder.() -> Unit = {}): T =
        decode(call { http.get("$baseUrl$path") { auth(); block() } }, ser)

    private suspend fun <T> post(path: String, json: String, ser: KSerializer<T>): T =
        decode(call {
            http.post("$baseUrl$path") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(json)
            }
        }, ser)

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (!resp.status.isSuccess()) {
            val text = runCatching { resp.bodyAsText() }.getOrDefault("")
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(
                status = resp.status.value,
                code = detail?.code ?: "http_${resp.status.value}",
                message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
            )
        }
        return resp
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
