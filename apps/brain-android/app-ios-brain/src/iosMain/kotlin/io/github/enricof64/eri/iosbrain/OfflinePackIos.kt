// SPDX-License-Identifier: MPL-2.0
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class)

package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.brainshell.offline.OfflinePackHost
import io.github.enricof64.eri.core.sync.offline.OfflinePackSchema
import io.github.enricof64.eri.core.sync.offline.SqlOfflinePackStore
import io.github.enricof64.eri.core.sync.offline.keychainPayloadCipher
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.store.openIosSqlDb
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSDate
import platform.Foundation.NSFileManager
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUserDomainMask
import platform.Foundation.timeIntervalSince1970

/**
 * The pocket pack (SPEC 898) of ERI Brain on iOS. The feature is OFF: [OFFLINE_PACK_ENABLED] is false until the pack has been
 * tried on a device against a real server, and with it off no file is created and no request is made. The file lives in
 * Application Support, out of every backup, and holds the pack SEALED with a key in the Keychain (this device only) that
 * sign-out deletes.
 */
internal val OFFLINE_PACK_ENABLED: Boolean = false

internal fun offlinePackHost(repository: BrainRepository): OfflinePackHost? {
    if (!OFFLINE_PACK_ENABLED) return null
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: return null
    val dir = "$base/ERIBrainOffline"
    NSFileManager.defaultManager.createDirectoryAtPath(dir, true, null, null)
    NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    val store = SqlOfflinePackStore(openIosSqlDb("$dir/${OfflinePackSchema.FILE}", OfflinePackSchema), ::keychainPayloadCipher)
    return OfflinePackHost(repository, store, now = { (NSDate().timeIntervalSince1970 * 1000).toLong() })
}
