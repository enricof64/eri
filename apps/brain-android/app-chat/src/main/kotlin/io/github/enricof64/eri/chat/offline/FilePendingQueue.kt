// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.offline

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.builtins.ListSerializer
import java.io.File

/** The [PendingQueue] on a JSON file (the interface and the in-memory one live in :core:chatui). */
class FilePendingQueue(private val file: File, private val io: CoroutineDispatcher = Dispatchers.IO) : PendingQueue {
    private val lock = Mutex()
    private val ser = ListSerializer(PendingTurn.serializer())

    private fun read(): List<PendingTurn> =
        if (file.isFile) runCatching { BrainJson.decodeFromString(ser, file.readText()) }.getOrDefault(emptyList()) else emptyList()

    private fun write(items: List<PendingTurn>) {
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".tmp")
        tmp.writeText(BrainJson.encodeToString(ser, items))
        if (!tmp.renameTo(file)) { file.delete(); tmp.renameTo(file) }
    }

    override suspend fun all() = withContext(io) { lock.withLock { read() } }
    override suspend fun add(turn: PendingTurn) = withContext(io) { lock.withLock { write(read() + turn) } }
    override suspend fun remove(turnIds: Set<String>) = withContext(io) { lock.withLock { write(read().filterNot { it.turnId in turnIds }) } }
    override suspend fun remap(localId: String, serverId: String) = withContext(io) {
        lock.withLock { write(read().map { if (it.conversationId == localId) it.copy(conversationId = serverId) else it }) }
    }
}
