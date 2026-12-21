// SPDX-License-Identifier: MPL-2.0
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.shared.share

import platform.Foundation.NSDate
import platform.Foundation.NSFileManager
import platform.Foundation.NSFileModificationDate
import platform.Foundation.NSString
import platform.Foundation.NSUTF8StringEncoding
import platform.Foundation.stringWithContentsOfFile
import platform.Foundation.timeIntervalSince1970

/** The App Group container the ERI apps and their extensions share (SPEC §470). */
object AppGroup {
    /**
     * The shared folder, or null when this build has no App Group (simulator and CI builds without `ERI_APPLE_TEAM` are not signed with
     * the entitlement): every caller must treat null as «nothing shared», never as an error.
     */
    fun containerPath(group: String = ShareInbox.GROUP): String? =
        NSFileManager.defaultManager.containerURLForSecurityApplicationGroupIdentifier(group)?.path
}

/** One share waiting in the inbox: its folder (where the files are) and what the extension wrote. */
class InboxItem(val folder: String, val manifest: ShareManifest)

/**
 * The disk half of the share inbox: `<group>/Inbox/<app>/<uuid>/manifest.json` (written last by the extension, so a folder without it
 * is still being written). Reading never throws; a folder that cannot be understood or is too old is deleted.
 */
object AppGroupInbox {
    private fun nowSeconds(): Long = NSDate().timeIntervalSince1970.toLong()

    private fun appDir(app: String): String? = AppGroup.containerPath()?.let { "$it/Inbox/$app" }

    /** The shares waiting for [app], oldest first. */
    fun pending(app: String, now: Long = nowSeconds()): List<InboxItem> {
        val dir = appDir(app) ?: return emptyList()
        val fm = NSFileManager.defaultManager
        val names = fm.contentsOfDirectoryAtPath(dir, error = null)?.filterIsInstance<String>() ?: return emptyList()
        val out = mutableListOf<InboxItem>()
        for (name in names) {
            val folder = "$dir/$name"
            val raw = NSString.stringWithContentsOfFile("$folder/${ShareInbox.MANIFEST}", encoding = NSUTF8StringEncoding, error = null)
            if (raw == null) {
                // no manifest: the extension is still writing, or it died; forget it only when it is clearly old
                val modified = (fm.attributesOfItemAtPath(folder, error = null)?.get(NSFileModificationDate) as? NSDate)?.timeIntervalSince1970
                if (modified != null && now - modified.toLong() > ShareInbox.MAX_AGE_SECONDS) fm.removeItemAtPath(folder, error = null)
                continue
            }
            val m = ShareInbox.parse(raw)
            if (m == null || m.app != app || ShareInbox.expired(m, now)) { fm.removeItemAtPath(folder, error = null); continue }
            out += InboxItem(folder, m)
        }
        return out.sortedBy { it.manifest.createdAt }
    }

    /** The share is handled: the folder and its files go. */
    fun remove(item: InboxItem) {
        NSFileManager.defaultManager.removeItemAtPath(item.folder, error = null)
    }

    /**
     * ERI Note and ERI Task: the text each waiting share means for the app ([text]), oldest first. The inbox stays the queue: a share leaves it
     * only when its [SharedText.done] runs, once the text was used (a kill or a profile switch in between loses nothing). A share with no
     * usable text is dropped here.
     */
    fun texts(app: String, text: (ShareManifest) -> String?): List<SharedText> =
        pending(app).mapNotNull { item ->
            val t = text(item.manifest)
            if (t == null) { remove(item); null } else SharedText(t) { remove(item) }
        }
}
