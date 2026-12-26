// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.offlinepack

import android.content.Context
import io.github.enricof64.eri.brainshell.offline.OfflinePackHost
import io.github.enricof64.eri.core.sync.offline.OfflinePackSchema
import io.github.enricof64.eri.core.sync.offline.SqlOfflinePackStore
import io.github.enricof64.eri.core.sync.offline.keystorePayloadCipher
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.store.openAndroidSqlDb
import java.io.File

/**
 * The pocket pack (SPEC 898) of ERI Brain on Android. The feature is OFF: [OFFLINE_PACK_ENABLED] is false until the pack has
 * been tried on a phone against a real server; with it off no file is created and no request is made. The file is in
 * `noBackupFilesDir` (out of every backup) and holds the pack SEALED with a per-profile Keystore key that sign-out deletes.
 */
internal val OFFLINE_PACK_ENABLED: Boolean = false

internal fun offlinePackHost(context: Context, repository: BrainRepository): OfflinePackHost? {
    if (!OFFLINE_PACK_ENABLED) return null
    val file = File(context.noBackupFilesDir, "offline-pack").apply { mkdirs() }.resolve(OfflinePackSchema.FILE)
    val store = SqlOfflinePackStore(openAndroidSqlDb(context, file.path, OfflinePackSchema), ::keystorePayloadCipher)
    return OfflinePackHost(repository, store, now = System::currentTimeMillis)
}
