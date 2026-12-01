// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.iosnote

import io.github.enricof64.eri.notes.ui.NotesWiki
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.wiki.WikiApi
import io.github.enricof64.eri.wiki.WikiIdentity
import io.github.enricof64.eri.wiki.WikiStorage
import io.github.enricof64.eri.wiki.wikiFor
import platform.Foundation.NSFileManager
import platform.Foundation.NSString
import platform.Foundation.NSURL
import platform.Foundation.NSUTF8StringEncoding
import platform.Foundation.NSNumber
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.create
import platform.Foundation.stringWithContentsOfFile
import platform.Foundation.writeToFile

/**
 * ERI Note's native wiki on iOS (SPEC §806, W10): the profile's client and a small offline cache of pages in files under
 * `Application Support/ERINote/wiki-<profile>`, one file per key, excluded from the iCloud backup (it is a cache of the server).
 * No assistant here yet: ERI Chat is a separate app on iOS and there is no hand-off for it.
 */
internal fun iosNotesWiki(repository: BrainRepository, pid: String, notesDirectory: String): NotesWiki = NotesWiki(
    identity = object : WikiIdentity {
        override val profileId: String = pid
        override suspend fun api(): WikiApi = repository.wikiFor(pid)
    },
    storage = object : WikiStorage { override val cache: KeyValueStorage = FileKeyValueStorage(wikiDirectory(notesDirectory, pid)) },
)

/** Where the cache of [pid] lives (and what logging out deletes). */
internal fun wikiDirectory(notesDirectory: String, pid: String): String = "$notesDirectory/wiki-$pid"

/** A [KeyValueStorage] of one small file per key (UTF-8 text); a missing or unreadable file is an absent key. */
internal class FileKeyValueStorage(private val dir: String) : KeyValueStorage {
    init {
        NSFileManager.defaultManager.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
        NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    }

    /** Keys carry `/` and `.`: every byte outside `[A-Za-z0-9_-]` becomes `~XX`, so two keys never share a file. */
    private fun file(key: String): String = buildString {
        append(dir).append('/')
        for (b in key.encodeToByteArray()) {
            val c = b.toInt() and 0xff
            val ch = c.toChar()
            if (c < 0x80 && (ch.isLetterOrDigit() || ch == '_' || ch == '-')) append(ch)
            else append('~').append(HEX[c shr 4]).append(HEX[c and 0x0f])
        }
    }

    override fun getString(key: String): String? =
        NSString.stringWithContentsOfFile(file(key), encoding = NSUTF8StringEncoding, error = null)

    override fun putString(key: String, value: String?) {
        if (value == null) NSFileManager.defaultManager.removeItemAtPath(file(key), error = null)
        else NSString.create(string = value).writeToFile(file(key), atomically = true, encoding = NSUTF8StringEncoding, error = null)
    }

    private companion object { const val HEX = "0123456789ABCDEF" }
}
