// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.ArtifactList
import io.github.enricof64.eri.shared.history.ArtifactPage

/**
 * What the viewer needs from the artifacts API (SPEC §18.2). An interface so
 * that the view model is tested with a fake, without network or Android.
 */
interface ArtifactSource {
    suspend fun list(conversationId: String): ArtifactList
    /** Every artifact of the user, across conversations, newest first (the "Artifacts" page). */
    suspend fun all(before: Double?): ArtifactPage
    suspend fun get(id: String, version: Int?): ArtifactContent
    /** The self-contained viewer document (§18.3), fetched with the token in the Authorization header. */
    suspend fun render(id: String, version: Int?, theme: String, lang: String): String
    /** The file's bytes (`/download`): the only source for binary versions such as a PDF. */
    suspend fun download(id: String, version: Int?): ByteArray
    /** #354: an action tapped in an OpenUI card -> an approval request; the server's `status`. */
    suspend fun cardAction(id: String, version: Int, action: String, form: Map<String, String>): String = "failed"
    /** The active profile's server base URL (no token): where a `map` artifact's tiles come from; null = unknown. */
    suspend fun serverBaseUrl(): String? = null
}

/** The real one: the API of the ACTIVE profile (same server and token as the history). */
class ApiArtifactSource(private val repository: BrainRepository) : ArtifactSource {
    override suspend fun list(conversationId: String) = repository.history().artifacts(conversationId)
    override suspend fun all(before: Double?) = repository.history().allArtifacts(before)
    override suspend fun get(id: String, version: Int?) = repository.history().artifact(id, version)
    override suspend fun render(id: String, version: Int?, theme: String, lang: String) =
        repository.history().renderArtifact(id, version, theme, lang)
    override suspend fun download(id: String, version: Int?) = repository.history().downloadArtifact(id, version)
    override suspend fun cardAction(id: String, version: Int, action: String, form: Map<String, String>) =
        repository.history().cardAction(id, version, action, form).status
    override suspend fun serverBaseUrl(): String? = repository.history().baseUrl
}
