// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.files.FakeBackend
import kotlinx.cinterop.ExperimentalForeignApi
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSDate
import platform.Foundation.NSFileManager
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUserDomainMask
import platform.Foundation.timeIntervalSince1970
import platform.UIKit.UIViewController

/**
 * The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios/ERIFiles). The login lives in this app's own Keychain
 * item (nothing is published to the other ERI apps yet: that needs the shared Keychain group, which needs a signed build).
 */
fun MainViewController(): UIViewController {
    val runtime = FilesRuntime.shared
    return ComposeUIViewController { FilesIosApp(runtime.appEnv) }
}

/** A real PDF and a few other files in the demo, all invented. */
internal fun seedDemoFiles(fake: FakeBackend) {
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

internal fun nowMs(): Long = (NSDate().timeIntervalSince1970 * 1000).toLong()

/** `Application Support/ERIFiles/db`: not Caches (the system may purge it), excluded from the iCloud backup (a cache of the server). */
@OptIn(ExperimentalForeignApi::class)
internal fun filesDirectory(): String {
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
    val root = "$base/ERIFiles"
    val dir = "$root/db"
    NSFileManager.defaultManager.createDirectoryAtPath(dir, true, null, null)
    NSURL.fileURLWithPath(root).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    return dir
}
