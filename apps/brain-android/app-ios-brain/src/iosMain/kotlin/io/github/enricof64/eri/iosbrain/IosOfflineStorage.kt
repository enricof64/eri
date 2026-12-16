// SPDX-License-Identifier: MPL-2.0
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.chat.data.AutonomyCache
import io.github.enricof64.eri.chat.data.BlobAutonomyCache
import io.github.enricof64.eri.chat.data.BlobChatCache
import io.github.enricof64.eri.chat.data.BlobStore
import io.github.enricof64.eri.chatui.offline.OfflineStores
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSData
import platform.Foundation.NSFileManager
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUserDomainMask
import platform.Foundation.dataWithContentsOfFile
import platform.Foundation.create
import platform.Foundation.writeToFile
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.usePinned
import platform.posix.memcpy

/** Text files in one folder, written atomically (the whole file or nothing), off the main thread. */
internal class IosFileBlobStore(private val dir: String) : BlobStore {
    private fun path(name: String) = "$dir/$name"

    override suspend fun read(name: String): String? = withContext(Dispatchers.Default) {
        NSData.dataWithContentsOfFile(path(name))?.toBytes()?.decodeToString()
    }

    override suspend fun write(name: String, text: String) {
        withContext(Dispatchers.Default) {
            NSFileManager.defaultManager.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
            check(text.encodeToByteArray().toNSData().writeToFile(path(name), atomically = true)) { "cannot write $name" }
        }
    }

    override suspend fun delete(name: String) {
        withContext(Dispatchers.Default) { NSFileManager.defaultManager.removeItemAtPath(path(name), error = null) }
    }
}

/**
 * Where ERI Brain's Chat tab keeps its offline copy (a copy of ERI Chat's, which stays untouched) (SPEC §392): one folder per profile under Application Support, excluded from the
 * iCloud backup (it is a copy of the server: a restored backup must not show old chats as current), and the profile's queue of
 * waiting messages in [kv] (the app's UserDefaults, under a key with the profile id).
 */
internal class IosOfflineStorage(private val kv: KeyValueStorage) {
    private val root: String by lazy {
        val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
        val dir = "$base/ERIBrainChatOffline"
        NSFileManager.defaultManager.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
        NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
        dir
    }

    fun forProfile(profileId: String): OfflineStores =
        OfflineStores(profileId, kv, BlobChatCache(IosFileBlobStore("$root/${safe(profileId)}")))

    /**
     * The agents' autonomy flags (Crew tile, roster) of one profile, kept in a file of its own folder so a cold start draws the
     * tiles before the server answers (Android's `autonomyCacheFor`). It lives under the profile's folder: [retain] removes it with it.
     */
    fun autonomyCache(profileId: String): AutonomyCache =
        BlobAutonomyCache(IosFileBlobStore("$root/${safe(profileId)}/agents-meta"))

    /**
     * A profile that is gone (signed out, removed) takes its copy of the chats AND its queue with it: its messages could only
     * go to a server the person has left, and the copy is that person's data.
     */
    fun retain(profileIds: Collection<String>) {
        val keep = profileIds.map(::safe).toSet()
        val fm = NSFileManager.defaultManager
        (fm.contentsOfDirectoryAtPath(root, error = null) ?: emptyList<Any?>()).mapNotNull { it as? String }.filter { it !in keep }.forEach { stale ->
            fm.removeItemAtPath("$root/$stale", error = null)
            kv.putString("eri.chat.pending.v1.$stale", null)
        }
    }

    private fun safe(id: String) = id.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)
}

private fun NSData.toBytes(): ByteArray {
    val n = length.toInt()
    val out = ByteArray(n)
    if (n > 0) out.usePinned { memcpy(it.addressOf(0), bytes, length) }
    return out
}

private fun ByteArray.toNSData(): NSData =
    if (isEmpty()) NSData() else usePinned { NSData.create(bytes = it.addressOf(0), length = size.toULong()) }
