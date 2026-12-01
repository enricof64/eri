// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

// Stays in :app-phone (same package as the shared rules of CallMotion.kt): it keeps its places in a JVM access-ordered
// LinkedHashMap with removeEldestEntry, which commonMain does not have, and it is only used by the Android call screens
// (the call screen is another activity started by Telecom). SPEC §541.

/**
 * Where a call was started on screen, so the call screen grows out of it: the orb out of the
 * keypad's call button, the header avatar out of the contact's avatar. The places are recorded
 * as the screens lay out ([record], window pixels, keyed «keypad» or the contact's name),
 * [arm]ed when the call is placed, and [take]n once by the call screen within [TTL_MS]
 * (the call screen is another activity, started by Telecom: no shared composition).
 */
object CallOrigin {
    const val KEYPAD = "keypad"
    const val TTL_MS = 8_000L
    private const val MAX = 64

    enum class Kind { BUTTON, AVATAR }

    data class Mark(val kind: Kind, val centerX: Float, val centerY: Float, val sizePx: Float, val atMillis: Long = 0)

    private val seen = object : LinkedHashMap<String, Mark>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Mark>?) = size > MAX
    }
    @Volatile private var armed: Mark? = null

    @Synchronized fun record(key: String, kind: Kind, centerX: Float, centerY: Float, sizePx: Float) {
        if (key.isBlank() || sizePx <= 0f) return
        seen[key] = Mark(kind, centerX, centerY, sizePx)
    }

    /** The call to [key] was just placed: its last place on screen becomes the entry. */
    @Synchronized fun arm(key: String?, now: Long) {
        armed = key?.let { seen[it] }?.copy(atMillis = now)
    }

    /** The armed entry, once; a stale one (a call that never reached the screen) is dropped. */
    @Synchronized fun take(now: Long): Mark? {
        val m = armed ?: return null
        armed = null
        return m.takeIf { now - it.atMillis in 0..TTL_MS }
    }

    /** The scale the moving element starts at: the origin's size over the target's. */
    fun startScale(m: Mark?, targetPx: Float): Float =
        if (m == null || targetPx <= 0f) 1f else (m.sizePx / targetPx).coerceIn(0.1f, 1f)

    @Synchronized internal fun clear() { seen.clear(); armed = null }
}
