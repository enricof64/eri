// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.content.Context
import android.os.Environment
import android.os.StatFs
import android.os.storage.StorageManager

/** The volumes the system lists, with their free space. Needs no permission: it only reads what the system says about its volumes. */
class AndroidStorageRoots(private val context: Context) {
    fun roots(): List<StorageRoot> {
        val manager = context.getSystemService(StorageManager::class.java) ?: return emptyList()
        return StorageRules.ordered(manager.storageVolumes.mapIndexed { i, v ->
            val dir = v.directory?.takeIf { v.state == Environment.MEDIA_MOUNTED }
            val stat = dir?.let { runCatching { StatFs(it.path) }.getOrNull() }
            StorageRoot(
                id = v.uuid ?: "primary-$i",
                kind = StorageRules.kindOf(v.isPrimary, v.isRemovable, v.getDescription(context)),
                description = v.getDescription(context),
                path = dir?.path,
                freeBytes = stat?.availableBytes ?: -1,
                totalBytes = stat?.totalBytes ?: -1,
            )
        })
    }

    /** All-files access, as the person set it on the system page. */
    fun accessMode(): AccessMode = StorageRules.accessMode(Environment.isExternalStorageManager())
}
