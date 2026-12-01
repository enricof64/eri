// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

/**
 * Fetches and caches aspect-preserving thumbnails for `m.image` bubbles (P1 point 1), over the
 * same authenticated `/v1/media/thumbnail` path [AvatarLoader] uses — see that class's doc for
 * why a bare image URL cannot work here either.
 *
 * Deliberately a SEPARATE, BOUNDED cache from [AvatarLoader]'s: an avatar set is small (one per
 * contact, rarely more than a few dozen over a session) and never expected to grow unbounded, but
 * a long scrollback can hold thousands of distinct image messages — an unbounded `ByteArray`
 * cache here would just be a slow memory leak for the life of the process. A plain `LinkedHashMap`
 * with `removeEldestEntry` (LRU by insertion/access order) caps it at [MAX_ENTRIES]; thumbnails
 * are small (`method=scale` at [THUMB_SIZE_PX], a few KB to maybe 100 KB each), so the cap is
 * generous on purpose rather than tuned to a measured ceiling.
 */
class ImageThumbnailLoader(private val api: MatrixApi, private val session: MatrixSession) {
    private val cache = object : LinkedHashMap<String, ByteArray>(MAX_ENTRIES, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, ByteArray>?): Boolean = size > MAX_ENTRIES
    }
    private val lock = Any()

    /** `null` for a malformed `mxc://` url, no active session, or any fetch failure — the bubble
     * then shows its placeholder box instead (see
     * [io.github.enricof64.eri.messaggi.ui.ImageBubble]). */
    suspend fun load(mxcUrl: String): ByteArray? {
        synchronized(lock) { cache[mxcUrl] }?.let { return it }
        val (server, mediaId) = parseMxcUrl(mxcUrl) ?: return null
        val account = session.current() ?: return null
        val token = session.accessToken() ?: return null
        return runCatching {
            api.mediaThumbnail(account.homeserverUrl, token, server, mediaId, THUMB_SIZE_PX, THUMB_SIZE_PX, method = "scale")
        }.getOrNull()?.also { synchronized(lock) { cache[mxcUrl] = it } }
    }

    private companion object {
        const val THUMB_SIZE_PX = 480
        const val MAX_ENTRIES = 80
    }
}
