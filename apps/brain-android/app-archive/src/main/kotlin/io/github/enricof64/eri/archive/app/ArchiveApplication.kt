// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.archive.BuildConfig
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.FilesOwnerData
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.FilesSessionProvider
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.NativeBackend
import io.github.enricof64.eri.files.PinStore
import io.github.enricof64.eri.files.SessionExchange
import io.github.enricof64.eri.files.SqlFilesCache
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openAndroidSqlDb
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.archive.sync.ArchiveSignOut
import io.github.enricof64.eri.archive.sync.SyncWorker
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileDefaults

/** Hand-written dependencies, as in the other apps: this app's own profiles and tokens (its own Keystore key) and one HTTP client. */
class ArchiveContainer(private val context: Context) {
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val http = brainHttpClient()
    val repository = BrainRepository(profiles, http)
    val roots = AndroidStorageRoots(context)
    /** The app's trash for local files (30 days), in private storage and outside every synced folder. */
    val trash = io.github.enricof64.eri.archive.trash.AppTrash(java.io.File(context.filesDir, "trash"))
    val sync = io.github.enricof64.eri.archive.sync.SyncStore(io.github.enricof64.eri.archive.sync.AndroidSyncPrefs(context))

    /** "Paste a token": a Files-only profile whose server IS the Files host and whose token is the `erif_` device token (checked by the screen first). */
    suspend fun addFilesTokenProfile(url: String, token: String) {
        val p = Profile(id = Profile.newId(), name = "ERI Files", serverUrl = url, filesUrl = url)
        profiles.save(p, token)
        profiles.setActive(p.id)
    }

    private val db: SqlDb by lazy { openAndroidSqlDb(context, "eri-archive-files.db", FilesSchema) }

    /** What the ERI Files place needs for one profile: the client of `:core:files` (backend, last-answer cache, pins). ONE per profile and address. */
    class ErifSession(val key: String, val owner: String, val backend: FilesBackend, val repo: FilesRepository, val pins: PinStore)

    private val erifSessions = HashMap<String, ErifSession>()
    private val providers = HashMap<String, Pair<String, FilesSessionProvider>>()

    /** The session of the brain-assist at the profile's address, renewed before it ends; the Files host never sees the ERI token itself. */
    private fun providerFor(profile: Profile): FilesSessionProvider = synchronized(providers) {
        val key = profile.serverUrl
        providers[profile.id]?.takeIf { it.first == key }?.second ?: FilesSessionProvider(
            mint = { eri -> SessionExchange(profile.serverUrl, { eri }, http).mint(eri) },
            nowMs = { System.currentTimeMillis() },
        ).also { providers[profile.id] = key to it }
    }

    /** Null when the profile's files server address cannot be worked out. */
    fun erifSession(profile: Profile): ErifSession? = synchronized(erifSessions) {
        val base = FilesEndpoint.resolve(profile) ?: return null
        val key = "${profile.id}|${profile.serverUrl}|${profile.filesUrl}"
        erifSessions[profile.id]?.takeIf { it.key == key }?.let { return it }
        val backend = GatedBackend(
            NativeBackend(base, { providerFor(profile).tokenFor(profiles.token(profile.id).orEmpty()) }, http, onUnauthorized = { providerFor(profile).rejected() }),
        )
        val repo = FilesRepository(backend, profile.id, SqlFilesCache(db), now = { System.currentTimeMillis() })
        ErifSession(key, profile.id, backend, repo, SqlPinStore(db, profile.id)).also { erifSessions[profile.id] = it }
    }

    val accounts = AccountManager(profiles, repository::verify, revokeToken = { server, token -> repository.authApi().logout(server, token) })

    /**
     * Signs the profile out: the device token is revoked on the server (best effort), then the profile and its token go, and so do the
     * copies fetched from the server and the profile's sync pairing; its background pass is cancelled. Files in the sync folder stay.
     */
    suspend fun signOut(id: String) {
        synchronized(erifSessions) { erifSessions.remove(id) }
        synchronized(providers) { providers.remove(id) }
        withContext(Dispatchers.IO) { FilesOwnerData.wipe(db, id) }
        accounts.logout(id) { p ->
            withContext(Dispatchers.IO) { ArchiveSignOut(context.cacheDir, sync) { SyncWorker.cancel(context) }.wipe(p.id) }
        }
    }
}

class ArchiveApplication : Application() {
    lateinit var container: ArchiveContainer
        private set

    override fun onCreate() {
        super.onCreate()
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = ArchiveContainer(this)
    }
}

val Context.archiveContainer: ArchiveContainer get() = (applicationContext as ArchiveApplication).container
