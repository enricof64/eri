// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.FolderShares
import io.github.enricof64.eri.shared.history.InviteRequest
import io.github.enricof64.eri.shared.history.RoleRequest
import io.github.enricof64.eri.shared.history.InvitablePeople
import io.github.enricof64.eri.shared.history.InvitablePerson
import io.github.enricof64.eri.shared.history.SharedInvitations
import io.github.enricof64.eri.shared.history.SharedMember
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.MemoryItem
import io.ktor.client.request.put
import kotlinx.serialization.Serializable
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer

/**
 * Shared chat folders (SPEC §805) for ONE profile: invite, accept/decline, members,
 * role, revoke, leave. Same host, token and error handling ([BrainApiException]) as
 * [HistoryApi]. The server answers 404 on every route while `SHARED_FOLDERS` is off:
 * clients read `GET /v1/history` → `shared_folders` to know whether to show the feature.
 */
class SharedFoldersApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun shares(folderId: String): FolderShares =
        decode(call { http.get("$baseUrl${shares(folderId, null)}") { bearerAuth(token) } }, FolderShares.serializer())

    /**
     * The people the owner can invite to this folder (registered users, minus the owner and whoever is already
     * in): the picker of the share sheet. Owner only; an older server answers 404 and the client types a name.
     */
    suspend fun candidates(folderId: String): List<InvitablePerson> =
        decode(call { http.get("$baseUrl/v1/history/projects/${seg(folderId)}/share-candidates") { bearerAuth(token) } },
            InvitablePeople.serializer()).people

    /** Owner only. 422 `shared.no_common_scope` when the two people share no group. */
    suspend fun invite(folderId: String, userId: String, role: String): SharedMember =
        decode(call {
            http.post("$baseUrl${shares(folderId, null)}") {
                bearerAuth(token); contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(InviteRequest.serializer(), InviteRequest(userId, role)))
            }
        }, SharedMember.serializer())

    suspend fun setRole(folderId: String, userId: String, role: String): SharedMember =
        decode(call {
            http.patch("$baseUrl${shares(folderId, userId)}") {
                bearerAuth(token); contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(RoleRequest.serializer(), RoleRequest(role)))
            }
        }, SharedMember.serializer())

    /** The owner revokes (also a pending invitation), or a member leaves ([userId] = themselves). */
    suspend fun remove(folderId: String, userId: String): SharedMember =
        decode(call { http.delete("$baseUrl${shares(folderId, userId)}") { bearerAuth(token) } }, SharedMember.serializer())

    suspend fun invitations(): SharedInvitations =
        decode(call { http.get("$baseUrl/v1/history/shared-invitations") { bearerAuth(token) } }, SharedInvitations.serializer())

    suspend fun accept(folderId: String): SharedMember = answer(folderId, "accept")

    suspend fun decline(folderId: String): SharedMember = answer(folderId, "decline")

    private suspend fun answer(folderId: String, verb: String): SharedMember =
        decode(call {
            http.post("$baseUrl/v1/history/shared-invitations/${seg(folderId)}/$verb") { bearerAuth(token) }
        }, SharedMember.serializer())

    /**
     * The memory of a SHARED work project (SPEC §812): read through the project's work scope on the server, so a member
     * never sees the owner's personal memories. [ProjectMemories.role] = owner / writer / viewer.
     */
    suspend fun projectMemories(folderId: String): ProjectMemories =
        decode(call { http.get("$baseUrl${base(folderId)}/memories") { bearerAuth(token) } }, ProjectMemories.serializer())

    suspend fun updateProjectMemory(folderId: String, memoryId: String, text: String) {
        call {
            http.patch("$baseUrl${base(folderId)}/memories/${seg(memoryId)}") {
                bearerAuth(token); contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(ProjectTextBody.serializer(), ProjectTextBody(text)))
            }
        }
    }

    suspend fun deleteProjectMemory(folderId: String, memoryId: String) {
        call { http.delete("$baseUrl${base(folderId)}/memories/${seg(memoryId)}") { bearerAuth(token) } }
    }

    /** The custom instructions of a work project (owner and writers; name, colour and folders stay the project's). */
    suspend fun setProjectInstructions(folderId: String, text: String) {
        call {
            http.put("$baseUrl${base(folderId)}/instructions") {
                bearerAuth(token); contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(ProjectInstructionsBody.serializer(), ProjectInstructionsBody(text)))
            }
        }
    }

    private fun base(folderId: String) = "/v1/history/projects/${seg(folderId)}"

    private fun shares(folderId: String, userId: String?) =
        "/v1/history/projects/${seg(folderId)}/shares" + (userId?.let { "/${seg(it)}" } ?: "")

    private fun seg(s: String) = s.encodeURLPathPart()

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

@Serializable
data class ProjectMemories(val role: String = "viewer", val results: List<MemoryItem> = emptyList()) {
    val canWrite: Boolean get() = role == "owner" || role == "writer"
}

@Serializable
private data class ProjectTextBody(val text: String)

@Serializable
private data class ProjectInstructionsBody(val instructions: String)
