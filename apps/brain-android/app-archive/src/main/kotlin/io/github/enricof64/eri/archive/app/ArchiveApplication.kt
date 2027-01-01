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
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.PinStore
import io.github.enricof64.eri.files.SqlUploadStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.filesui.AndroidIncomingFiles
import io.github.enricof64.eri.filesui.AndroidLocalFileHost
import io.github.enricof64.eri.archive.upload.UploadWork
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
    /** What was copied or cut, across places (phone to ERI Files is an upload, back is a download). In memory: it never outlives the app. */
    val clipboard = kotlinx.coroutines.flow.MutableStateFlow<io.github.enricof64.eri.archive.ops.Clip?>(null)
    /** The places the person added (file servers): a list in plain storage, one password each in the Keystore. */
    val places = io.github.enricof64.eri.archive.remote.PlaceStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context)) { Profile.newId() }
    /** The client of file servers: no redirect is followed (a password must not travel to a host nobody typed) and plain http goes only to a private address. */
    val davHttp: io.ktor.client.HttpClient by lazy { brainHttpClient(lanOnlyCleartext = true).config { followRedirects = false } }

    /** The source of a saved place, or null when its kind has no connector in this build. */
    fun remoteSource(r: io.github.enricof64.eri.archive.remote.PlaceRecord): io.github.enricof64.eri.archive.remote.RemoteSource? = when (r.kind) {
        io.github.enricof64.eri.archive.remote.PlaceRecord.Kind.WEBDAV -> io.github.enricof64.eri.archive.remote.DavClient(davHttp, r.address, r.user) { places.password(r.id) }
        io.github.enricof64.eri.archive.remote.PlaceRecord.Kind.SMB -> io.github.enricof64.eri.archive.smb.SmbFeature.connector
            ?.takeIf { io.github.enricof64.eri.archive.smb.SmbFeature.enabled }
            ?.let { c -> io.github.enricof64.eri.archive.smb.SmbRemote(c(r.address, r.share, r.user, places.password(r.id))) }
    }
    val sync = io.github.enricof64.eri.archive.sync.SyncStore(io.github.enricof64.eri.archive.sync.AndroidSyncPrefs(context))

    /** "Paste a token": a Files-only profile whose server IS the Files host and whose token is the `erif_` device token (checked by the screen first). */
    suspend fun addFilesTokenProfile(url: String, token: String) {
        val p = Profile(id = Profile.newId(), name = "ERI Files", serverUrl = url, filesUrl = url)
        profiles.save(p, token)
        profiles.setActive(p.id)
    }

    private val db: SqlDb by lazy { openAndroidSqlDb(context, "eri-archive-files.db", FilesSchema) }

    /** What the ERI Files place needs for one profile: the client of `:core:files` (backend, last-answer cache, pins). ONE per profile and address. */
    class ErifSession(
        val key: String, val owner: String, val backend: FilesBackend, val repo: FilesRepository, val pins: PinStore,
        /** The upload queue of the profile: ONE per profile (two drivers on one queue would append and commit twice). */
        val uploads: UploadManager,
        /** Copies kept on the phone: one per item and revision, the pinned ones survive the cleaning of the cache. */
        val host: AndroidLocalFileHost,
    )

    /** Files sent from another app, and the ones picked here, are copied to private storage first: the sender's grant ends with the screen. */
    val incoming = AndroidIncomingFiles(context)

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
        val pins = SqlPinStore(db, profile.id)
        val host = AndroidLocalFileHost(context, LocalFileIndex(db, profile.id, pins), { System.currentTimeMillis() })
        val uploads = UploadManager(backend, SqlUploadStore(db, profile.id), host.uploadSource(), { System.currentTimeMillis() }).also { it.start() }
        ErifSession(key, profile.id, backend, repo, pins, uploads, host).also { erifSessions[profile.id] = it }
    }

    /** The upload queue of a profile for the background worker; null when the profile is gone or has no files server. */
    fun uploadsFor(owner: String): UploadManager? =
        profiles.state.value.profiles.firstOrNull { it.id == owner }?.let { erifSession(it)?.uploads }

    /** Deletes the copies of incoming files whose upload is over (the jobs of EVERY profile count: the copies share one folder). */
    fun sweepIncoming() {
        val active = profiles.state.value.profiles.flatMap { uploadsFor(it.id)?.jobs?.value.orEmpty() }.filter { it.active }.map { it.source }
        incoming.sweep(active, System.currentTimeMillis())
    }

    val accounts = AccountManager(profiles, repository::verify, revokeToken = { server, token -> repository.authApi().logout(server, token) })

    /**
     * Signs the profile out: the device token is revoked on the server (best effort), then the profile and its token go, and so do the
     * copies fetched from the server and the profile's sync pairing; its background pass is cancelled. Files in the sync folder stay.
     */
    /** Files of the profile still waiting to go up: signing out drops them, so the screens say how many first. */
    fun pendingUploads(id: String): Int = SqlUploadStore(db, id).load().count { it.active }

    suspend fun signOut(id: String) {
        synchronized(erifSessions) { erifSessions.remove(id) }
        synchronized(providers) { providers.remove(id) }
        UploadWork.cancel(context, id)
        val wiped = withContext(Dispatchers.IO) { FilesOwnerData.wipe(db, id) }
        withContext(Dispatchers.IO) {
            // the copies kept on the phone and the incoming files that were waiting to be sent: they belong to the profile that is leaving
            wiped.localCopies.forEach { java.io.File(context.cacheDir, "eri-files/$it").delete(); java.io.File(context.filesDir, "eri-files-pinned/$it").delete(); java.io.File(context.filesDir, "eri-files-opened/$it").delete() }
            wiped.uploadSources.forEach { incoming.discard(it) }
        }
        accounts.logout(id) { p ->
            withContext(Dispatchers.IO) {
                ArchiveSignOut(context.cacheDir, sync) { SyncWorker.cancel(context) }.wipe(p.id)
                if (profiles.state.value.profiles.isEmpty()) {
                    // nobody is left: the partial downloads and every incoming copy go too
                    java.io.File(context.cacheDir, "eri-files").deleteRecursively()
                    java.io.File(context.filesDir, "eri-files-pinned").deleteRecursively()
                    java.io.File(context.filesDir, "eri-files-opened").deleteRecursively()
                    incoming.deleteAll()
                }
            }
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
