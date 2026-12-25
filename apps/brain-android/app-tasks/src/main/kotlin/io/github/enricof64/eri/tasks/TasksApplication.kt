// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks

import android.app.Application
import android.content.Context
import androidx.glance.appwidget.updateAll
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.NetworkReachability
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.store.TasksSchema
import io.github.enricof64.eri.store.openAndroidSqlDb
import io.github.enricof64.eri.tasks.data.SqliteTaskStore
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.data.dirty
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.push.TasksNotifier
import io.github.enricof64.eri.tasks.push.TasksPushManager
import io.github.enricof64.eri.tasks.reminders.ReminderReceiver
import io.github.enricof64.eri.tasks.reminders.ReminderSchedule
import io.github.enricof64.eri.tasks.reminders.ReminderScheduler
import io.github.enricof64.eri.tasks.reminders.toAlarm
import io.github.enricof64.eri.tasks.sync.ApiTasksRemote
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.sync.SyncScheduler
import io.github.enricof64.eri.tasks.widget.TodayTasksWidget
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.File
import kotlinx.datetime.TimeZone
import java.util.UUID

/** One profile's tasks: the local database, its sync and the actions on it. */
class ProfileTasks(val store: SqliteTaskStore, val sync: SyncCoordinator, val actions: TaskOps)

/** Hand-written dependencies (no DI framework for a few objects), as in ERI Note. */
class TasksContainer(private val context: Context) {
    /** This app's OWN profiles and tokens (its own Keystore key): sharing copies, never links. */
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val session = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = session::observe)
    val repository = BrainRepository(profiles, http)
    val accounts = AccountManager(profiles, repository::verify, session, revokeToken = { server, token -> repository.authApi().logout(server, token) }) { server, code -> repository.redeemPairing(server, code).token }
    val reachability = NetworkReachability(context)
    private val dir = File(context.noBackupFilesDir, "tasks")

    /** Outlives screens: a sync started by an edit finishes even if the screen closes. */
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val perProfile = HashMap<String, ProfileTasks>()

    /** SPEC brain-assist §182.5: the apps' theme synced with the server (edited on the web too). */
    val appSettings = io.github.enricof64.eri.appsettings.AppSettingsMirror(
        context, profiles, http, scope, listOf(io.github.enricof64.eri.appsettings.ThemeBinding(context)),
        // SPEC brain-assist §188.4: what only this phone decides in ERI Task, listed read-only on the web
        report = {
            deviceId to io.github.enricof64.eri.shared.appsettings.DeviceSettingsReport(
                label = "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}".trim().take(60),
                app = "tasks",
                local = mapOf(
                    "push_enabled" to kotlinx.serialization.json.JsonPrimitive(io.github.enricof64.eri.tasks.push.TasksPushManager.state.value.enabled),
                    "notifications_allowed" to kotlinx.serialization.json.JsonPrimitive(io.github.enricof64.eri.core.push.AppNotifications.canNotify(context)),
                    "exact_alarms" to kotlinx.serialization.json.JsonPrimitive(io.github.enricof64.eri.tasks.reminders.ReminderScheduler.canExact(context)),
                ),
            )
        },
    )
    private var sideEffects: Job? = null

    fun tasksFor(profileId: String): ProfileTasks = synchronized(perProfile) {
        perProfile.getOrPut(profileId) {
            val store = SqliteTaskStore(
                openAndroidSqlDb(context, dbFile(profileId).also { it.parentFile?.mkdirs() }.path, TasksSchema), Dispatchers.IO)
            val engine = SyncEngine(store, ApiTasksRemote.of(repository, http, profileId), { System.currentTimeMillis() }, { UUID.randomUUID().toString() })
            val sync = SyncCoordinator(store, engine, reachability, scope, onSynced = { afterChange() })
            val actions = TaskOps(store, { System.currentTimeMillis() }, { UUID.randomUUID().toString() },
                { TimeZone.currentSystemDefault() }) { afterLocalChange(profileId) }
            ProfileTasks(store, sync, actions)
        }
    }

    private fun dbFile(profileId: String) = File(dir, profileId.replace(Regex("[^A-Za-z0-9_-]"), "_") + ".db")

    fun activeTasks(): ProfileTasks? = profiles.state.value.active?.let { tasksFor(it.id) }
    fun activeSync(): SyncCoordinator? = activeTasks()?.sync

    /** The active profile's API for online-only actions (sharing, lists, server parse). */
    suspend fun api(): TasksApi? {
        val p = profiles.state.value.active ?: return null
        val token = profiles.token(p.id) ?: return null
        return TasksApi(p.serverUrl, token, http)
    }

    /**
     * The API of EXACTLY [profileId], for work kept in that profile's database
     * (the shopping queue): a profile switch never sends it as another account.
     */
    suspend fun apiFor(profileId: String): TasksApi? {
        val p = profiles.state.value.profiles.firstOrNull { it.id == profileId } ?: return null
        val token = profiles.token(p.id) ?: return null
        return TasksApi(p.serverUrl, token, http)
    }

    /** A local edit: sync soon (also in the background), then reminders and widget. */
    fun afterLocalChange(profileId: String) {
        tasksFor(profileId).sync.requestSoon()
        SyncScheduler.afterLocalChange(context)
        afterChange()
    }

    /** Anything changed locally or from the server: alarms and widget follow (debounced). */
    fun afterChange() {
        sideEffects?.cancel()
        sideEffects = scope.launch {
            delay(400)
            rescheduleNow()
            runCatching { TodayTasksWidget().updateAll(context) }
        }
    }

    fun rescheduleReminders() {
        scope.launch { rescheduleNow() }
    }

    private suspend fun rescheduleNow() {
        val snoozed = ReminderScheduler.snoozedAlarms(context)
        val tasks = activeTasks()?.store?.all() ?: run { ReminderScheduler.apply(context, snoozed); return }
        // ReminderScheduler.apply caps the total (Android allows 500 concurrent alarms per app)
        ReminderScheduler.apply(context, ReminderSchedule.alarms(tasks, System.currentTimeMillis(), TimeZone.currentSystemDefault(), limit = Int.MAX_VALUE).map { it.toAlarm() } + snoozed)
    }

    fun snoozeAlarm(localId: String, atMillis: Long) = ReminderReceiver.ringAt(context, localId, atMillis)

    /** «Log out»: unsynced tasks are never deleted without asking. */
    val logoutHooks = object : LogoutHooks {
        override val canKeepLocal = false

        override suspend fun unsynced(profile: Profile): Int = tasksFor(profile.id).store.dirty().size

        override suspend fun syncNow(profile: Profile): Int {
            val t = tasksFor(profile.id)
            if (profiles.state.value.active?.id == profile.id) t.sync.syncNow(force = true)
            return t.store.dirty().size
        }

        override suspend fun cleanup(profile: Profile, keepLocal: Boolean) {
            // ERI Task's push registration of this profile (server, with its token, + distributor)
            runCatching { TasksPushManager.forgetProfile(context, profile) }
            val t = synchronized(perProfile) { perProfile.remove(profile.id) }
            t?.sync?.stop()
            t?.store?.close()
            if (profiles.state.value.profiles.isEmpty()) SyncScheduler.cancelAll(context)
            val f = dbFile(profile.id)
            listOf("", "-wal", "-shm", "-journal").forEach { File(f.path + it).delete() }
            afterChange()
        }
    }

    /** Stable per-install id of this phone for the push registration (`device_id`). */
    val deviceId: String = PrefsKeyValueStorage(context).let { kv ->
        kv.getString(KEY_DEVICE_ID) ?: UUID.randomUUID().toString().also { kv.putString(KEY_DEVICE_ID, it) }
    }

    private companion object {
        const val KEY_DEVICE_ID = "tasks.device_id"
    }
}

class TasksApplication : Application() {
    lateinit var container: TasksContainer
        private set

    override fun onCreate() {
        super.onCreate()
        // Before anything reads the profiles: this deployment's default server (build setting).
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = TasksContainer(this)
        io.github.enricof64.eri.ui.theme.ThemeSettings.onUserChange = { container.appSettings.changed(io.github.enricof64.eri.shared.appsettings.AppSettingsFields.THEME) }
        SyncScheduler.schedulePeriodic(this)
        // «Liste condivise» and «Promemoria» exist before the first notification
        TasksNotifier.createChannels(this)
        ReminderScheduler.ensureChannel(this)
        container.rescheduleReminders()
        // ERI Task's own push (shared lists): the connector wants a re-registration at every start
        TasksPushManager.registerAll(this)
    }
}

val Context.tasksContainer: TasksContainer get() = (applicationContext as TasksApplication).container
