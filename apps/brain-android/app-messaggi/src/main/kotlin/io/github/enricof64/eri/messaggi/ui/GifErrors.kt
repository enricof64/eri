// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.shared.net.BrainApiException

/** Why sending a GIF failed, in terms a person can act on (SPEC §707). Before this every failure showed the raw
 * exception text (or nothing readable) in the chat's red error line. */
internal enum class GifFailure {
    /** The proxy link is gone (an hour passed, or the server restarted): search again. */
    EXPIRED,
    /** The server could not fetch the file from the GIF provider. */
    DOWNLOAD,
    /** brain-assist or the network could not be reached. */
    OFFLINE,
    /** The file is above the homeserver's upload limit. */
    TOO_BIG,
    /** The homeserver refused the upload or the message (no right to write here, quota). */
    REFUSED,
    /** Anything else. */
    OTHER,
}

internal fun classifyGifFailure(e: Throwable): GifFailure = when (e) {
    is BrainApiException -> when {
        e.status == 404 -> GifFailure.EXPIRED
        e.isNetwork || e.isAuth -> GifFailure.OFFLINE
        e.status in 500..599 -> GifFailure.DOWNLOAD
        else -> GifFailure.OTHER
    }
    is MatrixApiException -> when {
        e.status == 413 || e.errcode == "M_TOO_LARGE" -> GifFailure.TOO_BIG
        e.status == 403 -> GifFailure.REFUSED
        else -> GifFailure.OTHER
    }
    is GifTooBigException -> GifFailure.TOO_BIG
    else -> GifFailure.OTHER
}

/** The downloaded GIF is above the upload limit (checked before any upload). */
internal class GifTooBigException(val limitBytes: Long) : Exception("GIF above the upload limit")
