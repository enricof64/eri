// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfinance

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.finance.FinanceCache
import io.github.enricof64.eri.finance.FinanceSchema
import io.github.enricof64.eri.finance.PayloadCipher
import io.github.enricof64.eri.finance.SqlFinanceCache
import io.github.enricof64.eri.finance.keychainPayloadCipher
import io.github.enricof64.eri.financeui.AppLockController
import io.github.enricof64.eri.financeui.FinanceApp
import io.github.enricof64.eri.financeui.FinanceAppEnv
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.IosKeychain
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import io.github.enricof64.eri.store.openIosSqlDb
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSFileManager
import platform.Foundation.NSFileProtectionComplete
import platform.Foundation.NSFileProtectionKey
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUserDefaults
import platform.Foundation.NSUserDomainMask
import platform.UIKit.UIViewController
import kotlin.experimental.ExperimentalNativeApi
import kotlin.native.Platform
import kotlin.time.Clock

/**
 * `Application Support/ERIFinance`: excluded from iCloud and device backups, and in the file protection class `complete` (unreadable while
 * the device is locked). The class is set on the FOLDER, so every file SQLite creates in it (db, -wal, -shm) inherits it.
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private fun financeDirectory(): String {
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
    val dir = "$base/ERIFinance"
    val fm = NSFileManager.defaultManager
    fm.createDirectoryAtPath(dir, true, mapOf<Any?, Any?>(NSFileProtectionKey to NSFileProtectionComplete), null)
    fm.setAttributes(mapOf<Any?, Any?>(NSFileProtectionKey to NSFileProtectionComplete), ofItemAtPath = dir, error = null)
    NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    // v1 cache files held the figures in CLEAR: unlink them (the cache refills; dropping their rows would leave the text in free pages)
    (fm.contentsOfDirectoryAtPath(dir, null) as? List<*>)?.filterIsInstance<String>()
        ?.filter { !it.endsWith(FinanceSchema.FILE_SUFFIX) && !it.contains(FinanceSchema.FILE_SUFFIX + "-") }
        ?.forEach { fm.removeItemAtPath("$dir/$it", null) }
    return dir
}

private fun slug(profileId: String) = profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")

private fun dbFile(profileId: String) = "${financeDirectory()}/finance-${slug(profileId)}${FinanceSchema.FILE_SUFFIX}"

/** The key of one profile: random, in the Keychain as `WhenUnlockedThisDeviceOnly`, deleted on sign-out. */
private fun cipher(profileId: String): PayloadCipher = keychainPayloadCipher(slug(profileId))

private val open = mutableMapOf<String, SqlFinanceCache>()

private fun cacheFor(profileId: String): FinanceCache = open.getOrPut(profileId) { SqlFinanceCache(openIosSqlDb(dbFile(profileId), FinanceSchema), cipher(profileId)) }

/** Signing out: the profile's figures do not stay on the phone, and neither does the key that sealed them. */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private fun forget(profileId: String) {
    open.remove(profileId)?.close()
    val file = dbFile(profileId)
    listOf("", "-wal", "-shm", "-journal").forEach { NSFileManager.defaultManager.removeItemAtPath(file + it, null) }
    cipher(profileId).destroyKey()
}

private fun nowMillis(): Long = Clock.System.now().toEpochMilliseconds()

/** DEBUG SEAM (never in a release binary): `-eriDevDemo YES` opens straight in the demo, for screenshots, and skips the biometric lock (the demo holds invented figures only). */
@OptIn(ExperimentalNativeApi::class)
private fun devDemo(): Boolean = Platform.isDebugBinary && NSUserDefaults.standardUserDefaults.stringForKey("eriDevDemo")?.isNotBlank() == true

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios/ERIFinance). */
fun MainViewController(): UIViewController {
    // this app's OWN login (it does not join the shared Keychain group of the other ERI apps)
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), IosKeychain.create())
    val watch = SessionWatch(profiles, ::nowMillis)
    val repository = BrainRepository(profiles, brainHttpClient(observer = watch::observe))
    // Face ID / Touch ID with the passcode fallback; memory-only state, so every launch starts locked
    val demoShot = devDemo()
    val lock = if (demoShot) AppLockController.off() else AppLockController(LocalAuthenticator(), DefaultsLockSettings(), ::nowMillis)
    if (!demoShot) LockLifecycle.install(lock)
    val env = FinanceAppEnv(
        repository = repository,
        cacheFor = ::cacheFor,
        nowMs = ::nowMillis,
        appLock = lock,
        onSignedOut = ::forget,
        startInDemo = demoShot,
    )
    return ComposeUIViewController { FinanceApp(env, maxContentWidth = io.github.enricof64.eri.ui.theme.PhoneColumnMaxWidth, ownTheme = true) }
}
