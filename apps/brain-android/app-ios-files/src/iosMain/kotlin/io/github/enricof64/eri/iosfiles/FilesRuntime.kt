// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesAddressStore
import io.github.enricof64.eri.files.FilesConnectionTest
import io.github.enricof64.eri.files.FilesOwnerData
import io.github.enricof64.eri.files.FilesSessionProvider
import io.github.enricof64.eri.files.FilesTokenSignIn
import io.github.enricof64.eri.files.SessionExchange
import io.github.enricof64.eri.files.ShareUrl
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.IosNameNormalizer
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.NativeBackend
import io.github.enricof64.eri.files.SqlFilesCache
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.files.SqlUploadStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.filesui.FilesAccount
import io.github.enricof64.eri.filesui.FilesConnect
import io.github.enricof64.eri.filesui.FilesProfileEntry
import io.github.enricof64.eri.filesui.IosFilesStorage
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.filesui.IosLocalFileHost
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.IosKeychain
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openIosSqlDb
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSDate
import platform.Foundation.NSFileManager
import platform.Foundation.NSLocale
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUserDomainMask
import platform.Foundation.preferredLanguages
import platform.Foundation.timeIntervalSince1970
import platform.UIKit.UIViewController

/**
 * Everything the Files app keeps for the whole life of the process: the profile store, the database, ONE backend and ONE upload queue per
 * profile. The screen ([MainViewController]) and the background tasks ([IosFilesBackground]) both go through [FilesRuntime.shared], so a
 * background launch with no UI and a foreground run never drive the same queue from two places (two drivers would append and commit twice).
 */
@OptIn(ExperimentalForeignApi::class)
internal class FilesRuntime(private val dev: DevLaunchConfig?) {
    val keychain = IosKeychain.create()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    // the manifest allows cleartext for LAN scanners and printers: this client refuses plain http to any host outside the LAN or VPN
    val http = brainHttpClient(lanOnlyCleartext = true)
    val repository = BrainRepository(profiles, http)
    // a fixture run never touches the real database
    val db: SqlDb by lazy { openIosSqlDb(filesDirectory() + if (dev?.fixture == true) "/fixture-${nowMs()}.db" else "/eri-files.db", FilesSchema) }

    // ONE backend and ONE upload queue per profile in this process (two drivers on one queue would append and commit twice)
    class Session(val key: String, val backend: FilesBackend, val uploads: UploadManager)
    val sessions = HashMap<String, Session>()

    // The ERI token goes to brain-assist only; the Files host gets the short-lived session it mints (or a pasted `erif_` device token as it is).
    val providers = HashMap<String, Pair<String, FilesSessionProvider>>()
    fun providerFor(p: Profile): FilesSessionProvider = providers[p.id]?.takeIf { it.first == p.serverUrl }?.second
        ?: FilesSessionProvider(mint = { eri -> SessionExchange(p.serverUrl, { eri }, http).mint(eri) }, nowMs = ::nowMs).also { providers[p.id] = p.serverUrl to it }
    fun filesToken(p: Profile): suspend () -> String = { providerFor(p).tokenFor(profiles.token(p.id).orEmpty()) }

    // network scanners and printers: one list for the app, kept in the Keychain like the tokens
    val netHttp by lazy { io.github.enricof64.eri.devices.platformDeviceHttpClient() }
    val netDevices by lazy {
        io.github.enricof64.eri.filesui.DevicesEnv(io.github.enricof64.eri.devices.SavedDevices(secrets), io.github.enricof64.eri.devices.IosDeviceDiscovery(), { netHttp })
    }

    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** "Paste a token": a Files-only profile whose server IS the Files host and whose token is the `erif_` device token (checked first). */
    private val connect: FilesConnect = object : FilesConnect {
        private val signIn = FilesTokenSignIn(http)
        override suspend fun check(address: String, token: String) = signIn.check(address, token)
        override suspend fun connect(url: String, token: String) {
            val p = Profile(id = Profile.newId(), name = "ERI Files", serverUrl = url, filesUrl = url)
            profiles.save(p, token)
            profiles.setActive(p.id)
        }
    }

    /** The profile's files address for the "Files server" screen: the test asks the files server itself, saving rebuilds the session. */
    fun addressStore(p: Profile) = object : FilesAddressStore {
        override val serverUrl: String = p.serverUrl
        override val filesUrl: String? = p.filesUrl
        override suspend fun test(filesUrl: String?): ConnectionResult =
            FilesConnectionTest.run(FilesEndpoint.resolve(p.serverUrl, filesUrl), filesToken(p), http)
        override suspend fun save(filesUrl: String?) {
            val cur = profiles.state.value.profiles.firstOrNull { it.id == p.id } ?: return
            profiles.save(cur.copy(filesUrl = filesUrl?.takeIf { it.isNotBlank() }), null)
        }
    }

    fun build(
        backend: FilesBackend, owner: String, demo: Boolean, uploads: UploadManager?, host: IosLocalFileHost, account: FilesAccount? = null,
        onExitDemo: (() -> Unit)? = null, address: FilesAddressStore? = null, shareBase: String? = null, persistShare: (suspend (String) -> Unit)? = null,
    ): FilesEnv =
        FilesEnv(
            backend, FilesRepository(backend, owner, SqlFilesCache(db), backendId = if (demo) "demo" else "native", now = ::nowMs),
            SqlPinStore(db, owner), host, ::nowMs, demo, uploads, null, address, names = IosNameNormalizer,
            shareBase = MutableStateFlow(shareBase), persistShareBase = persistShare,
            account = account, onExitDemo = onExitDemo, connect = if (demo) null else connect, downloadsLabel = io.github.enricof64.eri.files.DeviceLabel.IPHONE,
            devices = if (demo) null else netDevices,
            locale = platform.Foundation.NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2),
            keep = if (demo) null else io.github.enricof64.eri.files.KeepDays(db, owner),
        )

    /** Forgets what this phone kept of [owner]: cached listings, pins, offline copies, previews and queued uploads. The files on the server are not touched. */
    fun wipeLocal(owner: String) {
        val wiped = FilesOwnerData.wipe(db, owner)
        wiped.localCopies.forEach { IosFilesStorage.dropLocalCopy(it) }
        wiped.uploadSources.forEach { IosFilesStorage.dropOutgoing(it) }
        IosFilesStorage.dropPreviews()
    }

    /** Sign out (App Review 5.1.1(v)): the server is asked to revoke THIS device's token (best effort, 5 s), what the phone kept goes, the profile and its token leave the Keychain. The files on the server are not touched. */
    suspend fun signOut(p: Profile) {
        val token = runCatching { profiles.token(p.id) }.getOrNull()
        if (!token.isNullOrBlank() && !p.shared) runCatching { withTimeoutOrNull(5_000) { repository.authApi().logout(p.serverUrl, token) } }
        sessions.remove(p.id)
        providers.remove(p.id)
        runCatching { wipeLocal(p.id) }
        profiles.remove(p.id)
    }

    fun accountFor(active: Profile, onAddProfile: () -> Unit): FilesAccount {
        fun detail(p: Profile) = p.serverUrl.removePrefix("https://").removePrefix("http://").trimEnd('/')
        fun nameOf(p: Profile) = p.displayName?.takeIf(String::isNotBlank) ?: p.name
        return FilesAccount(
            name = nameOf(active),
            detail = detail(active),
            initials = active.initials.ifBlank { "E" },
            profiles = profiles.state.value.profiles.map { FilesProfileEntry(it.id, nameOf(it), detail(it), it.initials.ifBlank { "?" }, it.id == active.id) },
            onSwitch = { id -> scope.launch { profiles.setActive(id) } },
            onAddProfile = onAddProfile,
            onSignOut = { scope.launch { signOut(active) } },
            version = (platform.Foundation.NSBundle.mainBundle.objectForInfoDictionaryKey("CFBundleShortVersionString") as? String).orEmpty(),
        )
    }

    fun hostFor(owner: String) = IosLocalFileHost(LocalFileIndex(db, owner, SqlPinStore(db, owner)), ::nowMs)

    /** Set by a tapped link (see `handleFilesLink`); the screen opens the invitations inbox and clears it. */
    val invitationLink = MutableStateFlow(false)

    /** The backend and the ONE upload queue of [p] in this process: the screens, and the background task, share them. */
    fun sessionFor(p: Profile, base: String): Session {
        val key = "${p.id}|${p.serverUrl}|${p.filesUrl}"
        return sessions[p.id]?.takeIf { it.key == key } ?: run {
            val backend: FilesBackend = GatedBackend(NativeBackend(base, filesToken(p), http, onUnauthorized = { providerFor(p).rejected() }))
            val host = hostFor(p.id)
            val uploads = UploadManager(backend, SqlUploadStore(db, p.id), host.uploadSource(), ::nowMs, names = IosNameNormalizer).also { it.start() }
            Session(key, backend, uploads).also { sessions[p.id] = it }
        }
    }

    /** The profiles that can have work to do in the background: the session of each one whose files address can be worked out. */
    fun sessionsToServe(): List<Pair<Profile, Session>> = profiles.state.value.profiles.mapNotNull { p ->
        FilesEndpoint.resolve(p)?.let { base -> p to sessionFor(p, base) }
    }

    val appEnv = FilesAppEnv(
        repository = repository,
        envFor = { p: Profile, onAddProfile: () -> Unit ->
            val base = FilesEndpoint.resolve(p)
            if (base == null) null else {
                val ses = sessionFor(p, base)
                // the public address of the share page: the profile's own, else paired with the files host; a person can type it once
                val shareBase = ShareUrl.clean(p.shareUrl) ?: ShareUrl.derive(base)
                build(
                    ses.backend, p.id, false, ses.uploads, hostFor(p.id), accountFor(p, onAddProfile),
                    address = addressStore(p), shareBase = shareBase,
                    persistShare = { v -> profiles.state.value.profiles.firstOrNull { it.id == p.id }?.let { profiles.save(it.copy(shareUrl = v), null) } },
                )
            }
        },
        connect = connect,
        demoEnv = { exitDemo ->
            val fake = FakeBackend(
                capabilities = Capabilities(NativeBackend.WRITE_PATH.supported + Capability.TRASH_PURGE + Capability.SHARE_FOLDER + Capability.INVITATIONS + Capability.EXTERNAL_LINKS),
                names = IosNameNormalizer,
                clockSec = { nowMs() / 1000 },
                folderOnlyDemo = true,
            )
            seedDemoFiles(fake)
            // the demo has its own cache key space ("demo"), so its answers never reach a real profile
            build(GatedBackend(fake), "demo", true, null, hostFor("demo"), onExitDemo = exitDemo, shareBase = "https://share.example")
        },
        themeStorage = object : io.github.enricof64.eri.ui.theme.ThemeStorage {
            private val defaults = platform.Foundation.NSUserDefaults.standardUserDefaults
            override fun get(): String? = defaults.stringForKey("eri_files_theme_mode")
            override fun put(value: String) { defaults.setObject(value, "eri_files_theme_mode") }
        },
        devPrepare = { dev?.seed(profiles) },
        devDemo = dev?.fixture == true,
        devOpen = dev?.open,
        text = FilesAppTexts.forLanguage((NSLocale.preferredLanguages.firstOrNull() as? String) ?: "en"),
        shares = if (dev == null) io.github.enricof64.eri.filesui.IosSharedFiles() else null,
        invitationLink = invitationLink,
        invitationLinkSeen = { invitationLink.value = false },
    )
    companion object {
        val shared: FilesRuntime by lazy { FilesRuntime(DevLaunchConfig.read()) }
    }
}
