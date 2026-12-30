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
 * The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios/ERIFiles). The login lives in this app's own Keychain
 * item (nothing is published to the other ERI apps yet: that needs the shared Keychain group, which needs a signed build).
 */
@OptIn(ExperimentalForeignApi::class)
fun MainViewController(): UIViewController {
    val dev = DevLaunchConfig.read()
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
    val connect = object : FilesConnect {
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

    val appEnv = FilesAppEnv(
        repository = repository,
        envFor = { p: Profile, onAddProfile: () -> Unit ->
            val base = FilesEndpoint.resolve(p)
            if (base == null) null else {
                val key = "${p.id}|${p.serverUrl}|${p.filesUrl}"
                val ses = sessions[p.id]?.takeIf { it.key == key } ?: run {
                    val backend: FilesBackend = GatedBackend(NativeBackend(base, filesToken(p), http, onUnauthorized = { providerFor(p).rejected() }))
                    val host = hostFor(p.id)
                    val uploads = UploadManager(backend, SqlUploadStore(db, p.id), host.uploadSource(), ::nowMs, names = IosNameNormalizer).also { it.start() }
                    Session(key, backend, uploads).also { sessions[p.id] = it }
                }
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
        devPrepare = { dev?.seed(profiles) },
        devDemo = dev?.fixture == true,
        devOpen = dev?.open,
        text = FilesAppTexts.forLanguage((NSLocale.preferredLanguages.firstOrNull() as? String) ?: "en"),
        shares = if (dev == null) io.github.enricof64.eri.filesui.IosSharedFiles() else null,
    )
    return ComposeUIViewController { FilesIosApp(appEnv) }
}

/** A real PDF and a few other files in the demo, all invented. */
private fun seedDemoFiles(fake: FakeBackend) {
    fake.addFile(
        "alice", "Reports/Quarterly summary.pdf",
        inventedPdf(
            "Quarterly summary",
            listOf(
                listOf("Garden club, invented figures", "Members: 42", "Meetings held: 6", "Seedlings shared: 310"),
                listOf("Budget", "Income: 1,200", "Spending: 950", "Left for spring: 250"),
                listOf("Next steps", "Order the new greenhouse film", "Book the hall for March"),
            ),
        ),
    )
    fake.addFile("alice", "Reports/Seed list.pdf", inventedPdf("Seed list", listOf(listOf("Tomatoes", "Basil", "Beans", "Squash"))))
    fake.addFile("alice", "Reports/Café menu.txt", "croissant\ncoffee".encodeToByteArray())
}

private fun nowMs(): Long = (NSDate().timeIntervalSince1970 * 1000).toLong()

/** `Application Support/ERIFiles/db`: not Caches (the system may purge it), excluded from the iCloud backup (a cache of the server). */
@OptIn(ExperimentalForeignApi::class)
private fun filesDirectory(): String {
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
    val root = "$base/ERIFiles"
    val dir = "$root/db"
    NSFileManager.defaultManager.createDirectoryAtPath(dir, true, null, null)
    NSURL.fileURLWithPath(root).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    return dir
}
