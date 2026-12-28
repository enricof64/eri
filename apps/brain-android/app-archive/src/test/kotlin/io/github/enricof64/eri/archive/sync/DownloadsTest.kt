// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The phone's side of the shared Downloads: the layout and merge live in `:core:files` (`DownloadsAreaTest`). */
class DownloadsTest {
    @Test fun theConfigIsUploadKeepIntoThePhonesOwnSubfolderWithStateOutside() {
        val f = SyncFolder("/storage/emulated/0/Download", "alice-files", "alice-phone", "p1", "Android", "/data/user/0/app/files/sync-state/x")
        val t = SyncRules.passConfig(f, "https://files.example.org", "erif_invented", adopt = false)
        listOf("\"direction\":\"upload-keep\"", "\"folder\":\"Da sistemare/Downloads/Android\"", "\"state_dir\":\"/data/user/0/app/files/sync-state/x\"").forEach { assertTrue(it in t, it) }
        // a deletion on the phone must never reach the server (owner decision 3): never the mirror direction
        assertFalse("upload-only" in t)
    }
}
