// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.FilePreview
import io.github.enricof64.eri.shared.history.FolderListing
import io.github.enricof64.eri.shared.history.FolderScope
import io.github.enricof64.eri.shared.history.ProjectFiles
import io.github.enricof64.eri.shared.history.ReindexStatus
import io.github.enricof64.eri.shared.history.SaveToProjectRequest
import io.github.enricof64.eri.shared.history.SaveToProjectResult

/** What the folder screens need (SPEC §21.3, §21.11): a project's or a chat's folders; a fake in tests. */
interface ProjectFolderSource {
    suspend fun folders(owner: String?, path: String?, query: String?, provider: String? = null): FolderListing
    suspend fun files(scope: FolderScope, folder: Int?, path: String?): ProjectFiles
    suspend fun preview(scope: FolderScope, path: String, provider: String? = null): FilePreview
    suspend fun reindex(scope: FolderScope): ReindexStatus
    suspend fun reindexStatus(scope: FolderScope): ReindexStatus
    suspend fun saveToProject(conversationId: String, messageId: String, body: SaveToProjectRequest): SaveToProjectResult
}

/** The real one: the API of the ACTIVE profile. */
class ApiProjectFolderSource(private val repository: BrainRepository) : ProjectFolderSource {
    private suspend fun api() = repository.projectFolders()
    override suspend fun folders(owner: String?, path: String?, query: String?, provider: String?) =
        api().folders(owner, path, query, provider)
    override suspend fun files(scope: FolderScope, folder: Int?, path: String?) = api().files(scope, folder, path)
    override suspend fun preview(scope: FolderScope, path: String, provider: String?) = api().preview(scope, path, provider)
    override suspend fun reindex(scope: FolderScope) = api().reindex(scope)
    override suspend fun reindexStatus(scope: FolderScope) = api().reindexStatus(scope)
    override suspend fun saveToProject(conversationId: String, messageId: String, body: SaveToProjectRequest) =
        api().saveToProject(conversationId, messageId, body)
}
