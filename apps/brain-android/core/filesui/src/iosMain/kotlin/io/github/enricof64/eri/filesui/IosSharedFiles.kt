// SPDX-License-Identifier: MPL-2.0
@file:OptIn(ExperimentalForeignApi::class)

package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.IosNameNormalizer
import io.github.enricof64.eri.shared.share.AppGroupInbox
import io.github.enricof64.eri.shared.share.ShareInbox
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import platform.Foundation.NSDate
import platform.Foundation.NSFileManager
import platform.Foundation.NSFileModificationDate
import platform.Foundation.NSNotificationCenter
import platform.Foundation.NSOperationQueue
import platform.Foundation.NSUUID
import platform.Foundation.timeIntervalSince1970
import platform.UIKit.UIApplicationDidBecomeActiveNotification

/**
 * The files shared to ERI Files from other apps (spec 1017). The share extension writes `Inbox/files/<id>/` in the App Group; when the app
 * comes to the front, [take] copies what is there to `Application Support/ERIFiles/shared-in/<id>/` (a queued upload can run long after
 * the inbox folder is gone) and empties the inbox. No App Group in this build = nothing arrives, never an error. A share that was shown
 * and closed without choosing a folder leaves its copy behind; copies older than a week are removed.
 */
class IosSharedFiles : SharedFilesSource {
    private val root get() = IosFiles.appDir("shared-in")

    override val ticks: Flow<Unit> = callbackFlow {
        trySend(Unit)
        val observer = NSNotificationCenter.defaultCenter.addObserverForName(UIApplicationDidBecomeActiveNotification, null, NSOperationQueue.mainQueue) { _ -> trySend(Unit) }
        awaitClose { NSNotificationCenter.defaultCenter.removeObserver(observer) }
    }

    override fun take(): List<IncomingFile> {
        val out = ArrayList<IncomingFile>()
        for (item in AppGroupInbox.pending(ShareInbox.APP_FILES)) {
            val dir = "$root/${NSUUID().UUIDString}"
            IosFiles.mkdirs(dir)
            for (p in SharedToFiles.plan(item.manifest)) {
                when (p) {
                    is SharedItem.FileCopy -> {
                        val to = "$dir/${NSUUIDName.next()}-${p.file}"
                        if (IosFiles.copy("${item.folder}/${p.file}", to)) out += IncomingFile(IosNameNormalizer.nfc(p.name), IosFiles.size(to), to)
                    }
                    is SharedItem.Link -> {
                        val to = "$dir/${NSUUIDName.next()}-link"
                        // a write that fails (a full disk) skips this link and leaves no truncated file behind
                        if (runCatching { IosFiles.append(to, p.bytes) }.onFailure { IosFiles.delete(to) }.isSuccess) {
                            out += IncomingFile(IosNameNormalizer.nfc(p.name), IosFiles.size(to), to)
                        }
                    }
                }
            }
            AppGroupInbox.remove(item)
        }
        sweep()
        return out
    }

    private fun sweep() {
        val now = NSDate().timeIntervalSince1970
        val fm = NSFileManager.defaultManager
        for (n in fm.contentsOfDirectoryAtPath(root, null)?.filterIsInstance<String>().orEmpty()) {
            val p = "$root/$n"
            val modified = (fm.attributesOfItemAtPath(p, null)?.get(NSFileModificationDate) as? NSDate)?.timeIntervalSince1970 ?: continue
            if (now - modified > 7 * 24 * 3600) IosFiles.delete(p)
        }
    }
}

/** A short unique prefix so two files of one share with the same name keep their own copies. */
private object NSUUIDName { fun next(): String = NSUUID().UUIDString.take(8) }
