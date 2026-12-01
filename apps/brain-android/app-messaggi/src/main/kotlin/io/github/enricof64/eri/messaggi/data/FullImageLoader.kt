// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

/**
 * Full-resolution raw bytes of an `mxc://` image, for the full-screen viewer (P1 point 1) — no
 * resizing server-side (unlike [ImageThumbnailLoader]) and no caching (a full-screen open is rare
 * compared to how many bubble thumbnails scroll past; caching full photos would be exactly the
 * unbounded-memory mistake [ImageThumbnailLoader]'s own doc explains avoiding for thumbnails,
 * just worse per entry).
 */
class FullImageLoader(private val api: MatrixApi, private val session: MatrixSession) {
    /** `null` for a malformed `mxc://` url, no active session, or any fetch failure. */
    suspend fun load(mxcUrl: String): ByteArray? {
        val (server, mediaId) = parseMxcUrl(mxcUrl) ?: return null
        val account = session.current() ?: return null
        val token = session.accessToken() ?: return null
        return runCatching { api.mediaDownload(account.homeserverUrl, token, server, mediaId) }.getOrNull()
    }
}
