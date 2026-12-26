// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import java.io.File

/**
 * What ERI Archive removes from the phone when a profile signs out: the copies fetched from the server (`cache/server-downloads`,
 * never pruned otherwise), the sync-folder pairing of that profile and its scheduled background pass. The files already in the sync
 * folder (the person's own Downloads) are never touched. Pure apart from [cancelWork], so it runs on the JVM with fakes.
 */
class ArchiveSignOut(
    private val cacheDir: File,
    private val sync: SyncStore,
    private val cancelWork: () -> Unit,
) {
    fun wipe(profileId: String) {
        File(cacheDir, "server-downloads").deleteRecursively()
        val paired = sync.folder()
        // the pairing holds the profile's token reference: it goes with the profile (a pairing of another profile stays)
        if (paired != null && paired.profileId == profileId) {
            cancelWork()
            sync.remove()
        }
    }
}
