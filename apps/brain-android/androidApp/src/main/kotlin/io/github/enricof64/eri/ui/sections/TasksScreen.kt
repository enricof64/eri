// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.sections

import android.content.Context
import android.text.format.DateUtils
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.systemBars
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.NetworkReachability
import io.github.enricof64.eri.store.TasksSchema
import io.github.enricof64.eri.store.openAndroidSqlDb
import io.github.enricof64.eri.tasks.data.SqliteTaskStore
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.dirty
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.sync.ApiTasksRemote
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.ui.TasksApp
import io.github.enricof64.eri.tasks.ui.TasksEnv
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import java.io.File
import java.util.Locale
import java.util.UUID

/**
 * Task is `:core:tasks`' own screen, the one of ERI Task (SPEC 605): the drawer with the lists and the smart views, swipe and drag,
 * the quick-add line, the sheet and the editor, the settings. What is Android's here: where the tasks live on the phone (one SQLite
 * file per profile, like ERI Task's, in this app's own folder) and the sync with the server, which the screen needs to be the same.
 * Reminders, the widget, the push of shared lists and the voice of the quick-add line stay ERI Task's.
 */
@Composable
fun TasksScreen() {
    val app = LocalContext.current.container
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val id = app.tasks.previewProfile ?: profiles.active?.id ?: return
    val env = remember(id) { app.tasks.env(id) }
    // the shell already pads for the system bars: the screen must not pad twice
    Box(Modifier.fillMaxSize().consumeWindowInsets(WindowInsets.systemBars)) { TasksApp(env) }
}

/** One profile's tasks on this phone: the store, its sync and the actions on it, opened on first use and kept for the process. */
class BrainTasks(private val context: Context, private val services: BrainServices) {
    private val reachability by lazy { NetworkReachability(context) }
    private val sessions = HashMap<String, Open>()
    private val dir by lazy { File(context.noBackupFilesDir, "brain-tasks") }

    /** DEBUG SEAM (the parity shots): another store for a profile; null = the SQLite file. */
    internal var storeFor: ((profileId: String) -> TaskStore)? = null

    /** DEBUG SEAM (the parity shots, which have no signed-in profile): the profile the screen opens. */
    internal var previewProfile: String? = null

    private class Open(val env: TasksEnv, val store: TaskStore, val sync: SyncCoordinator, val scope: CoroutineScope)

    private fun dbFile(profileId: String) = File(dir, profileId.replace(Regex("[^A-Za-z0-9_-]"), "_") + ".db")

    fun env(profileId: String): TasksEnv = synchronized(sessions) { sessions.getOrPut(profileId) { create(profileId) } }.env

    private fun create(profileId: String): Open {
        val store = storeFor?.invoke(profileId)
            ?: SqliteTaskStore(openAndroidSqlDb(context, dbFile(profileId).also { it.parentFile?.mkdirs() }.path, TasksSchema), Dispatchers.IO)
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val clock = System::currentTimeMillis
        val newId = { UUID.randomUUID().toString() }
        val api = ApiTasksRemote.apiOf(services.repository, services.http, profileId)
        val sync = SyncCoordinator(store, SyncEngine(store, ApiTasksRemote(api), clock, newId), reachability, scope)
        val ops = TaskOps(store, clock, newId, onLocalChange = { sync.requestSoon() })
        val lang = Locale.getDefault().language
        val now = { java.time.OffsetDateTime.now().toString() }
        val online = { if (!reachability.online()) throw BrainApiException(0, "network", "offline") }
        val env = TasksEnv(
            store, ops, sync, scope, clock, assistantName = "" /* the root provides LocalAssistantName (per person) */, online = reachability.onlineFlow,
            relativeAgo = { DateUtils.getRelativeTimeSpanString(it, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString() },
            profileKey = profileId, newId = newId, api = api,
            // the words the phone's parser could not place go to the server's (SPEC §44); offline = none
            parser = { text, lists, labels -> if (!reachability.online()) null else api().parse(text, lang, now(), lists, labels) },
            planner = { online(); api().plan(now(), lang) },
            splitter = { t ->
                online()
                // a task already on the server is read there (its notes, its existing steps); else its text
                val onServer = t.remoteId != null && t.remoteListId != null && !t.dirty
                api().breakdown(if (onServer) t.remoteListId else null, if (onServer) t.remoteId else null, t.fields.title, t.fields.notes, lang).steps
            },
            backHandler = { onBack -> BackHandler(onBack = onBack) },
        )
        return Open(env, store, sync, scope)
    }

    /** Tasks of [profileId] that are not on the server yet: from its open session, else from its file. */
    suspend fun unsynced(profileId: String): Int {
        synchronized(sessions) { sessions[profileId] }?.let { return it.store.dirty().size }
        val file = dbFile(profileId)
        if (!file.exists()) return 0
        val store = SqliteTaskStore(openAndroidSqlDb(context, file.path, TasksSchema), Dispatchers.IO)
        return try { store.dirty().size } finally { store.close() }
    }

    /** Sends what is waiting (the profile must be reachable), and says how much is still left. */
    suspend fun syncNow(profileId: String): Int {
        env(profileId)
        runCatching { synchronized(sessions) { sessions[profileId] }?.sync?.syncNow(force = true) }
        return unsynced(profileId)
    }

    /** Signing out: the profile's tasks do not stay on the phone. */
    fun forget(profileId: String) {
        synchronized(sessions) { sessions.remove(profileId) }?.let { it.sync.stop(); it.scope.cancel(); (it.store as? SqliteTaskStore)?.close() }
        val f = dbFile(profileId)
        listOf("", "-wal", "-shm", "-journal").forEach { File(f.path + it).delete() }
    }
}
