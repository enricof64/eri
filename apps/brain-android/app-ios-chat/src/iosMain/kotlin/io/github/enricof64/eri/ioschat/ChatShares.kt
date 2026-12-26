// SPDX-License-Identifier: MPL-2.0
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class)

package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.share.AppGroupInbox
import io.github.enricof64.eri.shared.share.ShareInbox
import platform.Foundation.NSFileManager
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSUUID

/**
 * SPEC §470: the oldest share the ERI Chat share extension left in the App Group inbox that is worth a chat. The inbox is the queue: this
 * only looks (its files are copied to the app's own temporary folder, `chat-attach/`, where the pickers put theirs; the composer deletes a file
 * by its path when it is removed or sent) and the folder stays until [SharedChat.done] runs, once the chat took the share. A share with nothing
 * usable in it is removed here and the next one is looked at. Limits, rejections and the text come from `ShareInbox.chatShare` (the same code as
 * Android's sheet). No App Group = null.
 */
internal fun nextChatShare(): SharedChat? {
    for (item in AppGroupInbox.pending(ShareInbox.APP_CHAT)) {
        val share = ShareInbox.chatShare(item.manifest, item.folder)
        val fm = NSFileManager.defaultManager
        val dir = NSTemporaryDirectory() + "chat-attach/"
        val files = share?.files.orEmpty().mapNotNull { f ->
            fm.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
            val dest = dir + NSUUID().UUIDString + "-" + f.name
            if (!fm.copyItemAtPath(f.uri, toPath = dest, error = null)) return@mapNotNull null
            PendingAttachment(id = NSUUID().UUIDString, uri = dest, name = f.name, mime = f.mime, size = f.size)
        }
        val text = share?.text.orEmpty()
        if (text.isBlank() && files.isEmpty()) { AppGroupInbox.remove(item); continue }
        return SharedChat(text, files) { AppGroupInbox.remove(item) }
    }
    return null
}
