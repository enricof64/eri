// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Text files in one folder of the app's private storage, each written whole or not at all, all I/O on [io].
 * The layout is the one the old `FileChatCache` used (`list-*.json`, `conv-*.json`), so a [BlobChatCache] over it
 * adopts the chats already cached. Sub-folders (a work space's own cache) are never touched.
 */
class FileBlobStore(
    private val dir: File,
    private val io: CoroutineDispatcher = Dispatchers.IO,
) : BlobStore {
    override suspend fun read(name: String): String? = withContext(io) {
        val f = File(dir, name)
        if (f.isFile) runCatching { f.readText() }.getOrNull() else null
    }

    override suspend fun write(name: String, text: String) = withContext(io) {
        dir.mkdirs()
        val f = File(dir, name)
        val tmp = File(dir, "$name.tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(f)) { f.delete(); tmp.renameTo(f) }
        Unit
    }

    override suspend fun delete(name: String) = withContext(io) { File(dir, name).delete(); Unit }

    override suspend fun names(): List<String> = withContext(io) {
        dir.listFiles { f -> f.isFile && !f.name.endsWith(".tmp") }?.sortedByDescending { it.lastModified() }?.map { it.name } ?: emptyList()
    }
}
