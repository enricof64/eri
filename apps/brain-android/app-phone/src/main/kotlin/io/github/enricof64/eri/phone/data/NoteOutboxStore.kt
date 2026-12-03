// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.Context
import io.github.enricof64.eri.phone.domain.ItemState
import io.github.enricof64.eri.phone.domain.NoteOutbox
import io.github.enricof64.eri.phone.domain.OutboxItem
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import java.io.File
import java.util.UUID

/**
 * The after-call notes waiting for the server (SPEC «after-call note»): a JSON index and the audio files in the app's private
 * `filesDir/postcall-notes`. The queue logic is [NoteOutbox] (pure, tested); this only persists what it returns, atomically
 * (temp file + rename), so a kill in the middle of a write never loses the queue.
 *
 * Nothing is read at construction: the container is built on the main thread at process start and a note file read there
 * would be disk I/O on the UI thread. The first access (from the uploader or the popup, off the main thread) loads it.
 */
class NoteOutboxStore(context: Context) {
    private val dir = File(context.applicationContext.filesDir, "postcall-notes")
    private val index = File(dir, "outbox.json")
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private val serializer = ListSerializer(OutboxItem.serializer())

    @Volatile private var loaded = false
    private val _items = MutableStateFlow<List<OutboxItem>>(emptyList())
    val items: StateFlow<List<OutboxItem>> = _items.asStateFlow()

    @Synchronized private fun ensure() {
        if (loaded) return
        dir.mkdirs()
        _items.value = runCatching { json.decodeFromString(serializer, index.readText()) }.getOrDefault(emptyList())
        loaded = true
    }

    /** Loads the queue (idempotent). Call it off the main thread. */
    fun load(): List<OutboxItem> { ensure(); return _items.value }

    fun audioFile(name: String): File = File(dir, name)

    /** A fresh file for a recording in progress. */
    fun newAudioFile(): File { ensure(); return File(dir, "rec-" + UUID.randomUUID().toString().take(12) + ".m4a") }

    fun newClientId(): String = UUID.randomUUID().toString()

    /** Applies [change] to the queue and saves the result; returns what is stored now. */
    @Synchronized fun update(now: Long = System.currentTimeMillis(), change: (List<OutboxItem>) -> List<OutboxItem>): List<OutboxItem> {
        ensure()
        val (pruned, files) = NoteOutbox.prune(change(_items.value), now)
        files.forEach { runCatching { File(dir, it).delete() } }
        persist(pruned)
        _items.value = pruned
        return pruned
    }

    @Synchronized fun enqueue(item: OutboxItem): List<OutboxItem> = update(item.createdAtMillis) { NoteOutbox.enqueue(it, item) }

    fun pending(): Boolean = _items.value.any { it.state == ItemState.PENDING }

    private fun persist(list: List<OutboxItem>) {
        dir.mkdirs()
        val tmp = File(dir, "outbox.json.tmp")
        runCatching {
            tmp.writeText(json.encodeToString(serializer, list))
            if (!tmp.renameTo(index)) { index.delete(); tmp.renameTo(index) }
        }
    }
}
