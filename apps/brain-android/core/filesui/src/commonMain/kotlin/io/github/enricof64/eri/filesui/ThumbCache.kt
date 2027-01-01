// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

/**
 * A small least-recently-used map for the pictures of a list: scrolling back over rows already seen must not ask the server again.
 * Not thread-safe on purpose: the list is drawn on one thread. The key is the item and its revision, so a changed file is a new entry.
 */
internal class ThumbCache<V : Any>(private val capacity: Int = 256) {
    private val map = LinkedHashMap<String, V>()

    fun get(key: String): V? {
        val v = map.remove(key) ?: return null
        map[key] = v
        return v
    }

    fun put(key: String, value: V) {
        map.remove(key)
        map[key] = value
        while (map.size > capacity) map.remove(map.keys.first())
    }

    val size: Int get() = map.size

    companion object {
        fun key(space: String, item: io.github.enricof64.eri.files.FileItem) = "$space/${item.id}/${item.etag}"
    }
}
