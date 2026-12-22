// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfinance

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.finance.FinanceCache
import io.github.enricof64.eri.finance.FinanceSchema
import io.github.enricof64.eri.finance.SqlFinanceCache
import io.github.enricof64.eri.financeui.AppLock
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

/** `Application Support/ERIFinance`, excluded from iCloud and device backups: the cache holds balances. */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private fun financeDirectory(): String {
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
    val dir = "$base/ERIFinance"
    NSFileManager.defaultManager.createDirectoryAtPath(dir, true, null, null)
    NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    return dir
}

private fun dbFile(profileId: String) = "${financeDirectory()}/finance-${profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")}.db"

private val open = mutableMapOf<String, SqlFinanceCache>()

private fun cacheFor(profileId: String): FinanceCache = open.getOrPut(profileId) { SqlFinanceCache(openIosSqlDb(dbFile(profileId), FinanceSchema)) }

/** Signing out: the profile's figures do not stay on the phone. */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private fun forget(profileId: String) {
    open.remove(profileId)?.close()
    val file = dbFile(profileId)
    listOf("", "-wal", "-shm", "-journal").forEach { NSFileManager.defaultManager.removeItemAtPath(file + it, null) }
}

private fun nowMillis(): Long = Clock.System.now().toEpochMilliseconds()

/** DEBUG SEAM (never in a release binary): `-eriDevDemo YES` opens straight in the demo, for screenshots. */
@OptIn(ExperimentalNativeApi::class)
private fun devDemo(): Boolean = Platform.isDebugBinary && NSUserDefaults.standardUserDefaults.stringForKey("eriDevDemo")?.isNotBlank() == true

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios/ERIFinance). */
fun MainViewController(): UIViewController {
    // this app's OWN login (it does not join the shared Keychain group of the other ERI apps)
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), IosKeychain.create())
    val watch = SessionWatch(profiles, ::nowMillis)
    val repository = BrainRepository(profiles, brainHttpClient(observer = watch::observe))
    val env = FinanceAppEnv(
        repository = repository,
        cacheFor = ::cacheFor,
        nowMs = ::nowMillis,
        // Face ID / passcode lock plugs in here (LocalAuthentication behind AppLock); None until then
        appLock = AppLock.None,
        onSignedOut = ::forget,
        startInDemo = devDemo(),
    )
    return ComposeUIViewController { FinanceApp(env) }
}
