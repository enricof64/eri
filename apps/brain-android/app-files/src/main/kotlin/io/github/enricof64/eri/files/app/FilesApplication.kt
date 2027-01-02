// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.files.BuildConfig
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FilesAddressStore
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesConnectionTest
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.ShareUrl
import io.github.enricof64.eri.files.FilesOwnerData
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesSessionProvider
import io.github.enricof64.eri.files.SessionExchange
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.SqlUploadStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.NativeBackend
import io.github.enricof64.eri.files.SqlFilesCache
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.filesui.AndroidIncomingFiles
import io.github.enricof64.eri.filesui.AndroidLocalFileHost
import io.github.enricof64.eri.files.FilesTokenSignIn
import io.github.enricof64.eri.devices.AndroidDeviceDiscovery
import io.github.enricof64.eri.devices.SavedDevices
import io.github.enricof64.eri.devices.platformDeviceHttpClient
import io.github.enricof64.eri.filesui.DevicesEnv
import io.github.enricof64.eri.filesui.FilesAccount
import io.github.enricof64.eri.filesui.FilesConnect
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.filesui.FilesProfileEntry
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import java.io.File
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openAndroidSqlDb

/** Hand-written dependencies, as in the other apps: this app's own profiles and tokens (its own Keystore key), one database, one HTTP client. */
class FilesContainer(private val context: Context) {
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    // the manifest allows cleartext for LAN scanners and printers: this client refuses plain http to any host outside the LAN or VPN
    val http = brainHttpClient(lanOnlyCleartext = true)
    val repository = BrainRepository(profiles, http)

    private val db: SqlDb by lazy { openAndroidSqlDb(context, "eri-files.db", FilesSchema) }

    /** What belongs to one profile in this process: its backend and its upload queue. ONE of each, shared by the screens and the worker. */
    private class Session(val key: String, val backend: FilesBackend, val uploads: UploadManager)

    private val sessions = HashMap<String, Session>()

    private fun sessionFor(profile: Profile): Session? = synchronized(sessions) {
        val base = FilesEndpoint.resolve(profile) ?: return null
        val key = "${profile.id}|${profile.serverUrl}|${profile.filesUrl}"
        sessions[profile.id]?.takeIf { it.key == key }?.let { return it }
        // the ERI token goes to brain-assist only; the Files host gets the short-lived session (or the pasted `erif_` device token as it is)
        val backend: FilesBackend = GatedBackend(NativeBackend(base, filesToken(profile), http, onUnauthorized = { providerFor(profile).rejected() }))
        val host = host(profile.id)
        // one manager per profile: two drivers on one queue would append and commit twice. The restart transition runs here, once.
        val uploads = UploadManager(backend, SqlUploadStore(db, profile.id), host.uploadSource(), { System.currentTimeMillis() }).also { it.start() }
        Session(key, backend, uploads).also { sessions[profile.id] = it }
    }

    private val providers = HashMap<String, Pair<String, FilesSessionProvider>>()

    /** The session of a profile: minted at the profile's brain-assist address with its ERI token, renewed before it ends. One per profile and address. */
    private fun providerFor(profile: Profile): FilesSessionProvider = synchronized(providers) {
        val key = profile.serverUrl
        providers[profile.id]?.takeIf { it.first == key }?.second ?: FilesSessionProvider(
            mint = { eri -> SessionExchange(profile.serverUrl, { eri }, http).mint(eri) },
            nowMs = { System.currentTimeMillis() },
        ).also { providers[profile.id] = key to it }
    }

    /** What goes in `Authorization` towards the Files host. Never the ERI token itself. */
    private fun filesToken(profile: Profile): suspend () -> String = { providerFor(profile).tokenFor(profiles.token(profile.id).orEmpty()) }

    /** "Paste a token": a Files-only profile whose server IS the Files host and whose token is the `erif_` device token (checked by the screen first). */
    suspend fun addFilesTokenProfile(url: String, token: String) {
        val p = Profile(id = Profile.newId(), name = "ERI Files", serverUrl = url, filesUrl = url)
        profiles.save(p, token)
        profiles.setActive(p.id)
    }

    /** Network scanners and printers: one list for the app (a scanner belongs to the home, not to a profile); plain HTTP to the LAN only, enforced by the clients. */
    private val netDevices by lazy { DevicesEnv(SavedDevices(KeystoreSecretStorage(context)), AndroidDeviceDiscovery(context), { netHttp }) }
    private val netHttp by lazy { platformDeviceHttpClient() }

    /** ONE host per profile: the screens and the documents provider share its download gate (two writers on one `.part` file would trample each other). */
    private val hosts = HashMap<String, AndroidLocalFileHost>()
    private fun host(owner: String): AndroidLocalFileHost = synchronized(hosts) {
        hosts.getOrPut(owner) { AndroidLocalFileHost(context, LocalFileIndex(db, owner, SqlPinStore(db, owner)), { System.currentTimeMillis() }) }
    }

    /** What the documents provider (the spaces in the system Files app) needs for a profile: the same session, queue and local files as the screens. Null for an unknown profile or one with no files server. */
    fun providerEnv(profileId: String): FilesEnv? = profiles.state.value.profiles.firstOrNull { it.id == profileId }?.let { envFor(it) }

    /** The upload queue's store of a profile, for an edit saved by another app through the provider (the worker runs it). */
    fun uploadStoreFor(owner: String): io.github.enricof64.eri.files.UploadStore = SqlUploadStore(db, owner)

    /** The upload queue of a profile for the background worker; null when the profile is gone or has no files server. */
    fun uploadsFor(owner: String): UploadManager? =
        profiles.state.value.profiles.firstOrNull { it.id == owner }?.let { sessionFor(it)?.uploads }

    /** Deletes the copies of files sent from another app whose upload is over (the jobs of EVERY profile count: the copies share one folder). */
    fun sweepIncoming() {
        val active = profiles.state.value.profiles.flatMap { uploadsFor(it.id)?.jobs?.value.orEmpty() }.filter { it.active }.map { it.source }
        incoming.sweep(active, System.currentTimeMillis())
    }

    /** Files sent from another app are copied here first (the sender's grant ends with the receiving screen). */
    val incoming = AndroidIncomingFiles(context)

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** The device-token sign-in the "Files server" screen offers: asks the server, and on Ok stores a Files-only profile and makes it the active one. */
    val connect = object : FilesConnect {
        private val signIn = FilesTokenSignIn(http)
        override suspend fun check(address: String, token: String) = signIn.check(address, token)
        override suspend fun connect(url: String, token: String) = addFilesTokenProfile(url, token)
    }

    /** What the profile menu shows: who is signed in, the other profiles, and the doors to add one or sign out. */
    private fun accountFor(active: Profile?, onAddProfile: () -> Unit): FilesAccount {
        val all = profiles.state.value.profiles
        fun detail(p: Profile) = p.serverUrl.removePrefix("https://").removePrefix("http://").trimEnd('/')
        return FilesAccount(
            name = active?.let { it.displayName?.takeIf(String::isNotBlank) ?: it.name } ?: "ERI Files",
            detail = active?.let(::detail).orEmpty(),
            initials = active?.initials?.takeIf { it.isNotBlank() } ?: "E",
            profiles = all.map { FilesProfileEntry(it.id, it.displayName?.takeIf(String::isNotBlank) ?: it.name, detail(it), it.initials.ifBlank { "?" }, it.id == active?.id) },
            onSwitch = { id -> scope.launch { profiles.setActive(id) } },
            onAddProfile = onAddProfile,
            onSignOut = active?.let { a -> { scope.launch { signOut(a.id) } } },
            version = BuildConfig.VERSION_NAME,
        )
    }

    /** Signs the profile out: the Files device token is revoked on the server (best effort), the token and the profile go, and so does what this phone kept of it. */
    val accounts = AccountManager(profiles, repository::verify, revokeToken = { server, token -> repository.authApi().logout(server, token) })

    /**
     * Forgets the profile on this phone: the token is revoked on the server, then the profile's cached listings, pins, offline copies and
     * queued uploads are deleted, and its background work cancelled. The files on the server are not touched.
     */
    /** Files of the profile still waiting to go up: signing out drops them, so the screens say how many first. */
    fun pendingUploads(id: String): Int = SqlUploadStore(db, id).load().count { it.active }

    suspend fun signOut(id: String) {
        synchronized(sessions) { sessions.remove(id) }
        synchronized(providers) { providers.remove(id) }
        UploadWork.cancel(context, id)
        accounts.logout(id) { withContext(Dispatchers.IO) { wipeLocal(it.id) } }
    }

    private fun wipeLocal(owner: String) {
        val wiped = FilesOwnerData.wipe(db, owner)
        val dir = File(context.cacheDir, "eri-files")
        // the pinned copies live in app storage, not in the cache: they belong to the profile too
        val pinnedDir = File(context.filesDir, "eri-files-pinned")
        // the opened copies are app storage too (they used to be in the cache): all three folders belong to the profile
        val openedDir = File(context.filesDir, "eri-files-opened")
        wiped.localCopies.forEach { File(dir, it).delete(); File(pinnedDir, it).delete(); File(openedDir, it).delete() }
        wiped.uploadSources.forEach { incoming.discard(it) }
        if (profiles.state.value.profiles.isEmpty()) {
            // nobody is left: partial downloads and every shared-in copy go too
            dir.deleteRecursively()
            pinnedDir.deleteRecursively()
            openedDir.deleteRecursively()
            incoming.deleteAll()
        }
    }

    /** The screens' environment for [profile]; null when its files server address cannot be worked out. */
    fun envFor(profile: Profile, onAddProfile: () -> Unit = {}): FilesEnv? {
        val s = sessionFor(profile) ?: return null
        // the public address of the share page: the profile's own, else paired with the files host; a person can type it once
        val shareBase = ShareUrl.clean(profile.shareUrl) ?: ShareUrl.derive(FilesEndpoint.resolve(profile))
        return build(s.backend, profile.id, demo = false, uploads = s.uploads, kick = { UploadWork.kick(context, profile.id) }, address = addressStore(profile), shareBase = shareBase, persist = { v -> profiles.save(profile.copy(shareUrl = v), null) }, account = accountFor(profile, onAddProfile), connect = connect)
    }

    /**
     * The profile's files address for the "Files server" screen. The test asks the files server itself (`GET /v1/files/spaces`) with
     * the profile's session (never the ERI token itself); saving writes `Profile.filesUrl` (null clears it) and keeps the token, which rebuilds the session and the screens.
     */
    private fun addressStore(profile: Profile) = object : FilesAddressStore {
        override val serverUrl: String = profile.serverUrl
        override val filesUrl: String? = profile.filesUrl
        override suspend fun test(filesUrl: String?): ConnectionResult =
            FilesConnectionTest.run(FilesEndpoint.resolve(profile.serverUrl, filesUrl), filesToken(profile), http)
        override suspend fun save(filesUrl: String?) {
            val cur = profiles.state.value.profiles.firstOrNull { it.id == profile.id } ?: return
            profiles.save(cur.copy(filesUrl = filesUrl?.takeIf { it.isNotBlank() }), null)
        }
    }

    /** Invented files for a first look: nothing is stored or sent. Everything is switched on so every screen can be tried. */
    fun demoEnv(onExit: () -> Unit): FilesEnv = build(
        GatedBackend(FakeBackend(capabilities = Capabilities(NativeBackend.WRITE_PATH.supported + Capability.TRASH_PURGE + Capability.SHARE_FOLDER + Capability.INVITATIONS + Capability.EXTERNAL_LINKS), folderOnlyDemo = true, clockSec = { System.currentTimeMillis() / 1000 })),
        "demo", demo = true, uploads = null, kick = null, address = null, shareBase = "https://share.example", onExitDemo = onExit,
    )

    private fun build(backend: FilesBackend, owner: String, demo: Boolean, uploads: UploadManager?, kick: (() -> Unit)?, address: FilesAddressStore?, shareBase: String? = null, persist: (suspend (String) -> Unit)? = null, account: FilesAccount? = null, connect: FilesConnect? = null, onExitDemo: (() -> Unit)? = null): FilesEnv {
        val pins = SqlPinStore(db, owner)
        val now = { System.currentTimeMillis() }
        // a demo owner has its own cache key space, so demo answers never reach a real profile
        return FilesEnv(
            backend, FilesRepository(backend, owner, SqlFilesCache(db), backendId = if (demo) "demo" else "native", now = now),
            pins, host(owner), now, demo, uploads, kick, address, shareBase = kotlinx.coroutines.flow.MutableStateFlow(shareBase), persistShareBase = persist,
            account = account, onExitDemo = onExitDemo, connect = connect ?: this.connect,
            devices = if (demo) null else netDevices,
            downloadsLabel = io.github.enricof64.eri.files.DeviceLabel.ANDROID,
            locale = java.util.Locale.getDefault().language,
            keep = if (demo) null else io.github.enricof64.eri.files.KeepDays(db, owner),
        )
    }
}

class FilesApplication : Application() {
    lateinit var container: FilesContainer
        private set

    override fun onCreate() {
        super.onCreate()
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = FilesContainer(this)
    }
}

val Context.filesContainer: FilesContainer get() = (applicationContext as FilesApplication).container
