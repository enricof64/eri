package io.github.enricof64.eri.messaggi.data

import java.util.concurrent.ConcurrentHashMap

/**
 * Fetches and caches `mxc://` avatar thumbnails over the authenticated Matrix media endpoint
 * (P2 feedback point 2: "show contact photos"). Synapse 1.145 (verified live, 2026-11-09:
 * `/v1/media/thumbnail` 401s with no token, `/v3/media/thumbnail` 404s outright — the legacy
 * unauthenticated path is gone) only serves media with a Bearer token, so this cannot be a plain
 * image URL handed to some image-loading library; it has to go through [MatrixApi] like every
 * other call here.
 *
 * One small in-memory cache for this process's lifetime (avatars rarely change mid-session). A
 * failed fetch caches nothing, so a transient hiccup is retried on the next read instead of being
 * stuck broken until the app restarts.
 */
class AvatarLoader(private val api: MatrixApi, private val session: MatrixSession) {
    private val cache = ConcurrentHashMap<String, ByteArray>()

    /** `null` for anything that is not a well-formed `mxc://server/mediaId` url, for no active
     * session, or on any fetch failure (network, 404, ...) — callers fall back to whatever comes
     * next in their own avatar chain (an Android contact photo, then initials). */
    suspend fun load(mxcUrl: String, sizePx: Int = DEFAULT_SIZE_PX): ByteArray? {
        val key = "$mxcUrl@$sizePx"
        cache[key]?.let { return it }
        val (server, mediaId) = parseMxc(mxcUrl) ?: return null
        val account = session.current() ?: return null
        val token = session.accessToken() ?: return null
        return runCatching { api.mediaThumbnail(account.homeserverUrl, token, server, mediaId, sizePx) }
            .getOrNull()
            ?.also { cache[key] = it }
    }

    private fun parseMxc(url: String): Pair<String, String>? {
        if (!url.startsWith("mxc://")) return null
        val rest = url.removePrefix("mxc://")
        val slash = rest.indexOf('/')
        if (slash <= 0 || slash == rest.length - 1) return null
        return rest.substring(0, slash) to rest.substring(slash + 1)
    }

    private companion object {
        const val DEFAULT_SIZE_PX = 96
    }
}
