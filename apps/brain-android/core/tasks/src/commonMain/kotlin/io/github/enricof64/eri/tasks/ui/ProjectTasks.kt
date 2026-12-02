// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.RemoteItem
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TasksApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

/**
 * The «Tasks» section of a project page (Chat project page, Work project home): the person's OWN open tasks filed under
 * the project, and a quick add that files the new one there. One piece, used by every surface; it talks to the same
 * server routes as ERI Task (`GET /v1/items?type=task&project=`, `POST /v1/tasks`, `PATCH …/tasks/{id}`), so it needs the
 * network (the offline copy lives in ERI Task) and shows a quiet line when there is none.
 */
interface ProjectTasksRemote {
    suspend fun open(projectId: String): List<RemoteItem>
    suspend fun add(projectId: String, title: String)
    suspend fun complete(item: RemoteItem)
}

/** The routes above, over [TasksApi]. */
class ApiProjectTasksRemote(private val api: suspend () -> TasksApi) : ProjectTasksRemote {
    override suspend fun open(projectId: String): List<RemoteItem> =
        api().items(type = "task", project = projectId, status = "open").items.filter { it.type == "task" }

    @OptIn(ExperimentalUuidApi::class)
    override suspend fun add(projectId: String, title: String) {
        api().create(null, Uuid.random().toString(), TaskFields(title = title, projectId = projectId))
    }

    override suspend fun complete(item: RemoteItem) {
        val list = item.listId
        val id = item.taskId
        if (list == null || id == null) throw BrainApiException(0, "tasks.not_found", "task cannot be addressed")
        api().update(list, id, TaskFields(title = item.title, done = true), setOf("done"), item.etag)
    }
}

data class ProjectTasksUi(
    val items: List<RemoteItem> = emptyList(),
    val loaded: Boolean = false,
    val loading: Boolean = false,
    /** Error code of the last failed call (`network`, `tasks.project_not_found`, …); null = fine. */
    val error: String? = null,
    val adding: Boolean = false,
)

/** State and actions of one project's task section. Pure logic over [ProjectTasksRemote], tested on the JVM. */
class ProjectTasks(private val remote: ProjectTasksRemote, val projectId: String, private val scope: CoroutineScope) {
    private val _ui = MutableStateFlow(ProjectTasksUi())
    val ui: StateFlow<ProjectTasksUi> = _ui.asStateFlow()

    private suspend fun guarded(block: suspend () -> Unit) {
        try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) {
            _ui.update { it.copy(error = (e as? BrainApiException)?.code ?: "error") }
        }
    }

    fun load() {
        if (_ui.value.loading) return
        _ui.update { it.copy(loading = true) }
        scope.launch {
            guarded {
                val rows = remote.open(projectId)
                _ui.update { it.copy(items = rows, loaded = true, error = null) }
            }
            _ui.update { it.copy(loading = false) }
        }
    }

    /** Files a new task under the project; false-y titles are ignored. The list is read again, so what shows is the server's. */
    fun add(title: String) {
        val t = title.trim()
        if (t.isEmpty() || _ui.value.adding) return
        _ui.update { it.copy(adding = true) }
        scope.launch {
            var ok = false
            guarded { remote.add(projectId, t); ok = true }
            _ui.update { it.copy(adding = false, error = if (ok) null else it.error) }
            if (ok) load()
        }
    }

    fun complete(item: RemoteItem) {
        _ui.update { s -> s.copy(items = s.items.filterNot { it.id == item.id }) }        // gone at once; reread on a failure
        scope.launch {
            var ok = false
            guarded { remote.complete(item); ok = true }
            if (!ok) load()
        }
    }
}
