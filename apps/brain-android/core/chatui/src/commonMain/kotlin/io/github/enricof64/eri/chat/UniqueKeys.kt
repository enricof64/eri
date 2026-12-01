// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import kotlin.concurrent.Volatile

/**
 * The one place a list becomes the rows of a LazyColumn/LazyRow/LazyGrid.
 *
 * Compose throws `IllegalArgumentException: Key "…" was already used` — a
 * crash of the whole app — when two items of one lazy list share a key. A
 * duplicate is a bug upstream (a merge that appended instead of replacing),
 * but it must never take the UI down: here the later occurrence wins (the
 * newest version of that row), the earlier ones are dropped, and the drop is
 * logged (non-fatal) with [where] — the list that produced it.
 */
object UniqueKeys {
    /** Logs a dropped duplicate; overridable in tests. */
    @Volatile
    var report: (where: String, key: Any) -> Unit = ::logDuplicateKey

    /**
     * [items] with each [key] once, in order; a repeated key keeps its LAST
     * occurrence. Returns [items] itself when there is nothing to drop.
     */
    fun <T> unique(items: List<T>, where: String, key: (T) -> Any): List<T> {
        if (items.size < 2) return items
        val lastIndex = HashMap<Any, Int>(items.size * 2)
        items.forEachIndexed { i, it -> lastIndex[key(it)] = i }
        if (lastIndex.size == items.size) return items
        val out = ArrayList<T>(lastIndex.size)
        items.forEachIndexed { i, it ->
            val k = key(it)
            if (lastIndex[k] == i) out += it else report(where, k)
        }
        return out
    }
}


/** The platform log of a dropped duplicate: Android `Log.w`, iOS NSLog. */
internal expect fun logDuplicateKey(where: String, key: Any)
