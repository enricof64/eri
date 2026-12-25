// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.notes.account.KeptNotes
import io.github.enricof64.eri.notes.data.SqliteNoteStore
import io.github.enricof64.eri.notes.sync.ApiNotesRemote
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import io.github.enricof64.eri.notes.sync.SyncEngine
import io.github.enricof64.eri.notes.sync.SyncScheduler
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
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

/** One profile's notes: the local database and its sync. */
class ProfileNotes(val store: SqliteNoteStore, val sync: SyncCoordinator)

/** Hand-written dependencies: a few objects do not need a DI framework. */
class NotesContainer(private val context: Context) {
    /** This app's OWN profiles and tokens (its own Keystore key): sharing copies, never links. */
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    /** Sees every authenticated response: a 401 to the active token shows the "change token" banner. */
    val session = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = session::observe)
    val repository = BrainRepository(profiles, http)
    /** Change token, log out, switch/remove profiles (core:network, shared with ERI Chat). */
    val accounts = AccountManager(profiles, repository::verify, session, revokeToken = { server, token -> repository.authApi().logout(server, token) }) { server, code -> repository.redeemPairing(server, code).token }
    private val notesDir = File(context.noBackupFilesDir, "notes")
    private val kept = KeptNotes(notesDir)

    /** The family's shared "can we reach the server" rule (core:network), the same as ERI Chat's. */
    val reachability = NetworkReachability(context)

    /** Outlives screens: syncs started by an edit finish even if the editor closes. */
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    private val perProfile = HashMap<String, ProfileNotes>()

    /** SPEC brain-assist §182.5: the person's preferences of this app (theme, text size, ERI, list) synced with the server. */
    val appSettings = io.github.enricof64.eri.appsettings.AppSettingsMirror(
        context, profiles, http, scope,
        listOf(io.github.enricof64.eri.appsettings.ThemeBinding(context), NotesPrefs.Binding(context)),
        // SPEC brain-assist §188.4: what only this phone decides in ERI Note, listed read-only on the web
        report = {
            deviceId to io.github.enricof64.eri.shared.appsettings.DeviceSettingsReport(
                label = "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}".trim().take(60),
                app = "notes",
                local = mapOf(
                    "push_enabled" to kotlinx.serialization.json.JsonPrimitive(io.github.enricof64.eri.notes.push.NotesPushManager.state.value.enabled),
                    "notifications_allowed" to kotlinx.serialization.json.JsonPrimitive(io.github.enricof64.eri.core.push.AppNotifications.canNotify(context)),
                ),
            )
        },
    )

    /** The notes of [profileId] (one database file per profile, in no_backup/). */
    fun notesFor(profileId: String): ProfileNotes = synchronized(perProfile) {
        perProfile.getOrPut(profileId) {
            val file = dbFile(profileId)
            // The same account logged out earlier with "keep them on this phone": take its notes back.
            profiles.state.value.profiles.firstOrNull { it.id == profileId }?.let { kept.adopt(it, file) }
            val store = SqliteNoteStore(context, file)
            val engine = SyncEngine(
                store = store,
                remote = ApiNotesRemote(repository, profileId),
                clock = { System.currentTimeMillis() / 1000 },
                conflictTitle = { title, at -> context.getString(R.string.conflict_title, title, conflictDate(at)) },
                untitled = context.getString(R.string.untitled),
                newId = { UUID.randomUUID().toString() },
            )
            // SPEC §185: the home widget follows the database (local edits and syncs alike)
            widgetRedraw(store)
            ProfileNotes(store, SyncCoordinator(store, engine, reachability, scope))
        }
    }

    @OptIn(kotlinx.coroutines.FlowPreview::class)
    private fun widgetRedraw(store: SqliteNoteStore) {
        scope.launch {
            store.changes.drop(1).debounce(1_500).collect { io.github.enricof64.eri.notes.widget.NotesWidget.refresh(context) }
        }
    }

    /** Stable per-install id for the push registration (SPEC §185). */
    val deviceId: String = PrefsKeyValueStorage(context).let { kv ->
        kv.getString(KEY_DEVICE_ID) ?: UUID.randomUUID().toString().also { kv.putString(KEY_DEVICE_ID, it) }
    }

    private companion object {
        const val KEY_DEVICE_ID = "notes.device_id"
    }

    private fun dbFile(profileId: String) = File(notesDir, profileId.replace(Regex("[^A-Za-z0-9_-]"), "_") + ".db")

    /** What "Log out" means for notes: unsynced notes are never deleted without an explicit choice. */
    val logoutHooks = object : LogoutHooks {
        override val canKeepLocal = true

        override suspend fun unsynced(profile: Profile): Int = notesFor(profile.id).store.dirty().size

        override suspend fun syncNow(profile: Profile): Int {
            val notes = notesFor(profile.id)
            // The sync talks with the ACTIVE profile's token: another profile cannot be synced from here.
            if (profiles.state.value.active?.id == profile.id) notes.sync.syncNow(force = true)
            return notes.store.dirty().size
        }

        override suspend fun cleanup(profile: Profile, keepLocal: Boolean) {
            // ERI Note's push registration of this profile (server + distributor)
            runCatching { io.github.enricof64.eri.notes.push.NotesPushManager.forgetProfile(context, profile) }
            io.github.enricof64.eri.notes.wiki.clearAndroidWikiCache(context, profile.id)
            val notes = synchronized(perProfile) { perProfile.remove(profile.id) }
            notes?.sync?.stop()
            notes?.store?.close()
            if (profiles.state.value.profiles.isEmpty()) SyncScheduler.cancelAll(context)
            val file = dbFile(profile.id)
            if (keepLocal) kept.keep(profile, file) else KeptNotes.deleteDatabase(file)
        }
    }

    /** The active profile's sync (WorkManager job); null without a profile. */
    fun activeSync(): SyncCoordinator? = profiles.state.value.active?.let { notesFor(it.id).sync }

    /** A local edit happened: sync soon in the app, and once the network is there in the background. */
    fun afterLocalChange(profileId: String) {
        notesFor(profileId).sync.requestSoon()
        SyncScheduler.afterLocalChange(context)
    }

    /** «8 Oct 14:02»: no `/` (the title becomes a file name on Nextcloud). */
    private fun conflictDate(epochSeconds: Long): String {
        val locale = Locale.getDefault()
        val pattern = android.text.format.DateFormat.getBestDateTimePattern(locale, "dMMMHHmm")
        return SimpleDateFormat(pattern, locale).format(Date(epochSeconds * 1000))
    }
}

class NotesApplication : Application() {
    lateinit var container: NotesContainer
        private set

    override fun onCreate() {
        super.onCreate()
        // Before anything reads the profiles: this deployment's default server (build setting).
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = NotesContainer(this)
        // SPEC brain-assist §188.2: this phone is left out of the «refresh» its own edits trigger
        container.repository.notesPushDevice = container.deviceId
        io.github.enricof64.eri.ui.theme.ThemeSettings.onUserChange = { container.appSettings.changed(io.github.enricof64.eri.shared.appsettings.AppSettingsFields.THEME) }
        NotesPrefs.onUserChange = { field -> container.appSettings.changed(field) }
        SyncScheduler.schedulePeriodic(this)
        // SPEC §185: the channel exists before the first notification; the connector wants a re-registration at every start
        io.github.enricof64.eri.notes.push.NotesNotifier.createChannels(this)
        io.github.enricof64.eri.notes.push.NotesPushManager.registerAll(this)
    }
}

val Context.notesContainer: NotesContainer get() = (applicationContext as NotesApplication).container
