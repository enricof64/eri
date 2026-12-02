// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.sync.withPermit

/**
 * Process-wide cache and throttle for the images of wiki pages (SPEC §806). The Kia manual's pages carry many screenshots: without a
 * limit every image of a long page would be requested at once, and without a cache scrolling back would refetch them.
 * Bounded by BYTES (not by count: a diagram and a photo are not the same weight); least recently used leaves first.
 */
internal object WikiAssets {
    const val PARALLEL = 3
    const val MAX_BYTES = 24L * 1024 * 1024

    private val gate = Semaphore(PARALLEL)
    private val lock = Mutex()
    private val cache = LinkedHashMap<String, ByteArray>()
    private var bytes = 0L

    suspend fun fetch(key: String, load: suspend () -> ByteArray?): ByteArray? {
        lock.withLock { cache.remove(key)?.also { cache[key] = it } }?.let { return it }
        val got = gate.withPermit { load() } ?: return null
        lock.withLock { put(key, got) }
        return got
    }

    suspend fun remember(key: String, value: ByteArray) = lock.withLock { put(key, value) }

    private fun put(key: String, value: ByteArray) {
        if (value.size > MAX_BYTES / 2) return                         // a single huge file is shown but not kept
        cache.remove(key)?.let { bytes -= it.size }
        cache[key] = value
        bytes += value.size
        while (bytes > MAX_BYTES && cache.size > 1) {
            val oldest = cache.keys.first()
            bytes -= cache.remove(oldest)!!.size
        }
    }

    /** For tests. */
    suspend fun reset() = lock.withLock { cache.clear(); bytes = 0 }
    suspend fun size(): Int = lock.withLock { cache.size }
    suspend fun held(): Long = lock.withLock { bytes }
}
