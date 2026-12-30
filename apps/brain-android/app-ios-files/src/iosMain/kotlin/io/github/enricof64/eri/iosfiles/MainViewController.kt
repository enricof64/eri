// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FakeBackend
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
    class Session(val key: String, val env: FilesEnv)
    val sessions = HashMap<String, Session>()

    // network scanners and printers: one list for the app, kept in the Keychain like the tokens
    val netHttp by lazy { io.github.enricof64.eri.devices.platformDeviceHttpClient() }
    val netDevices by lazy {
        io.github.enricof64.eri.filesui.DevicesEnv(io.github.enricof64.eri.devices.SavedDevices(secrets), io.github.enricof64.eri.devices.IosDeviceDiscovery(), { netHttp })
    }

    fun build(backend: FilesBackend, owner: String, demo: Boolean, uploads: UploadManager?, host: IosLocalFileHost, account: FilesAccount? = null, onExitDemo: (() -> Unit)? = null): FilesEnv =
        FilesEnv(
            backend, FilesRepository(backend, owner, SqlFilesCache(db), backendId = if (demo) "demo" else "native", now = ::nowMs),
            SqlPinStore(db, owner), host, ::nowMs, demo, uploads, null, names = IosNameNormalizer,
            account = account, onExitDemo = onExitDemo, downloadsLabel = io.github.enricof64.eri.files.DeviceLabel.IPHONE,
            devices = if (demo) null else netDevices,
            locale = platform.Foundation.NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2),
        )

    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** Sign out (App Review 5.1.1(v)): the server is asked to revoke THIS device's token (best effort, 5 s), the cached listing is dropped, the profile and its token leave the Keychain. The files on the server are not touched. */
    suspend fun signOut(p: Profile) {
        val token = runCatching { profiles.token(p.id) }.getOrNull()
        if (!token.isNullOrBlank() && !p.shared) runCatching { withTimeoutOrNull(5_000) { repository.authApi().logout(p.serverUrl, token) } }
        sessions.remove(p.id)
        runCatching { SqlFilesCache(db).clear() }
        profiles.remove(p.id)
    }

    fun accountFor(p: Profile) = FilesAccount(
        name = p.displayName?.takeIf(String::isNotBlank) ?: p.name,
        detail = p.serverUrl.removePrefix("https://").removePrefix("http://").trimEnd('/'),
        initials = p.initials.ifBlank { "E" },
        onSignOut = { scope.launch { signOut(p) } },
    )

    fun hostFor(owner: String) = IosLocalFileHost(LocalFileIndex(db, owner, SqlPinStore(db, owner)), ::nowMs)

    val appEnv = FilesAppEnv(
        repository = repository,
        envFor = { p: Profile ->
            val base = FilesEndpoint.resolve(p)
            if (base == null) null else {
                val key = "${p.id}|${p.serverUrl}|${p.filesUrl}"
                sessions[p.id]?.takeIf { it.key == key }?.env ?: run {
                    val backend: FilesBackend = GatedBackend(NativeBackend(base, { profiles.token(p.id).orEmpty() }, http))
                    val host = hostFor(p.id)
                    val uploads = UploadManager(backend, SqlUploadStore(db, p.id), host.uploadSource(), ::nowMs, names = IosNameNormalizer).also { it.start() }
                    build(backend, p.id, false, uploads, host, accountFor(p)).also { sessions[p.id] = Session(key, it) }
                }
            }
        },
        demoEnv = { exitDemo ->
            val fake = FakeBackend(
                capabilities = Capabilities(NativeBackend.WRITE_PATH.supported + Capability.TRASH_PURGE + Capability.SHARE_FOLDER),
                names = IosNameNormalizer,
            )
            seedDemoFiles(fake)
            // the demo has its own cache key space ("demo"), so its answers never reach a real profile
            build(GatedBackend(fake), "demo", true, null, hostFor("demo"), onExitDemo = exitDemo)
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
