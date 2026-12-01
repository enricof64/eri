// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class)

package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.share.AppGroupInbox
import io.github.enricof64.eri.shared.share.ShareInbox
import platform.Foundation.NSFileManager
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSUUID

/**
 * SPEC §470: what the ERI Chat share extension left in the App Group inbox. Each file is copied to the app's own temporary folder
 * (`chat-attach/`, where the pickers put theirs; the composer deletes a file by its path when it is removed or sent) and the group folder
 * is deleted, so nothing stays shared. Limits, rejections and the text come from `ShareInbox.chatShare` (the same code as Android's
 * sheet). No App Group = empty list.
 */
internal fun drainChatShares(): List<SharedChat> =
    AppGroupInbox.pending(ShareInbox.APP_CHAT).mapNotNull { item ->
        val share = ShareInbox.chatShare(item.manifest, item.folder)
        val fm = NSFileManager.defaultManager
        val dir = NSTemporaryDirectory() + "chat-attach/"
        val files = share?.files.orEmpty().mapNotNull { f ->
            fm.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
            val dest = dir + NSUUID().UUIDString + "-" + f.name
            if (!fm.copyItemAtPath(f.uri, toPath = dest, error = null)) return@mapNotNull null
            PendingAttachment(id = NSUUID().UUIDString, uri = dest, name = f.name, mime = f.mime, size = f.size)
        }
        AppGroupInbox.remove(item)
        share?.let { SharedChat(it.text, files) }?.takeIf { it.text.isNotBlank() || it.files.isNotEmpty() }
    }
