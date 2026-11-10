package io.github.enricof64.eri.messaggi.data

import java.io.File
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Downloads an `mxc://` audio/video file to a local cache file and hands back the [File] (P1
 * points 2-3: voice-note/audio and video playback) — never a direct streaming URL+headers handed
 * to [android.media.MediaPlayer]/`VideoView`, even though both support that (`setDataSource`/
 * `setVideoURI` with a headers map). Verified live against this homeserver, 2026-11-09: a `Range`
 * request on `/_matrix/client/v1/media/download/...` gets back a plain `200` with the full body,
 * not a `206` with `Accept-Ranges` — Synapse here does not support partial content on that path.
 * Without range support, a player's own seek (dragging the progress bar, or `VideoView`'s
 * built-in `MediaController`) against the live URL would silently misbehave (re-request from the
 * start, or just fail) instead of landing at the requested position. A local file sidesteps that
 * entirely: once downloaded, seeking is a plain local-file seek, which always works correctly.
 * The cost is no playback before the download finishes — accepted on purpose given the
 * alternative is "seeking sometimes doesn't work" for a feature whose whole point is `play/pause
 * + a scrub bar`.
 *
 * One cache entry per `mxc://` url, named by its own media id so repeat opens of the same message
 * (scrolling past it twice) are free. Never evicted by this class — [android.content.Context]'s
 * own cache directory is already subject to the OS's normal low-space cleanup, which is the right
 * place for that policy, not a second one duplicated here.
 */
class MediaFileCache(private val api: MatrixApi, private val session: MatrixSession, private val cacheDir: File) {
    // One Mutex per in-flight mxc url: two bubbles for the SAME message (e.g. the narrow and wide
    // layouts briefly both mounted during a rotation) must not race two concurrent downloads into
    // the same destination file.
    private val locks = ConcurrentHashMap<String, Mutex>()

    /** `null` for a malformed `mxc://` url, no active session, or a download failure (network,
     * 404, disk full, ...) — callers show a retry affordance, never a silent empty player. */
    suspend fun fileFor(mxcUrl: String): File? {
        val (server, mediaId) = parseMxcUrl(mxcUrl) ?: return null
        val dest = File(cacheDir, "msg-$server-$mediaId")
        if (dest.length() > 0L) return dest
        val account = session.current() ?: return null
        val token = session.accessToken() ?: return null
        val lock = locks.getOrPut(mxcUrl) { Mutex() }
        return lock.withLock {
            // Re-check: another caller may have finished the download while this one waited for
            // the lock.
            if (dest.length() > 0L) return@withLock dest
            runCatching {
                api.downloadMediaToFile(account.homeserverUrl, token, server, mediaId, dest)
                dest
            }.onFailure { dest.delete() }.getOrNull()
        }
    }

    /** Local-only lookup for an `mxc://` url already downloaded by a PAST [fileFor] call — never
     * touches the network, unlike [fileFor] itself. `null` both for a malformed url and for one
     * never fetched; callers do not need to tell the two apart, both mean "nothing to show yet".
     *
     * This is what makes [io.github.enricof64.eri.messaggi.ui.FileBubble]'s PDF thumbnail
     * generation safe to run unconditionally on every composition rather than only on an explicit
     * tap: generating that thumbnail needs the WHOLE file already on disk (see that function's own
     * doc on why — a PDF's cross-reference table can sit anywhere in the byte stream, so there is
     * no cheap "peek at the first few KB" path), and the whole point of this class being "lazy, not
     * eager" (see its own doc) is that scrolling past a bubble must never trigger a NEW download on
     * its own. Checking here first lets a bubble light up its preview for free once the file is
     * ALREADY local — e.g. Enrico tapped "apri" on it earlier this session — without ever deciding
     * to call [fileFor] (and pay for a real fetch) just because the bubble recomposed. */
    fun cachedFileFor(mxcUrl: String): File? {
        val (server, mediaId) = parseMxcUrl(mxcUrl) ?: return null
        return File(cacheDir, "msg-$server-$mediaId").takeIf { it.length() > 0L }
    }
}
