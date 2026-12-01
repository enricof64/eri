// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.temporary

/** How long a lost connection (or the app in the background) may last before a temporary chat is over: the server's `EPHEMERAL_TTL_S` (SPEC §713.5). */
const val RECONNECT_WINDOW_MS = 300_000L

/** Why a temporary chat is not running. */
enum class TemporaryEnd {
    /** The person ended it. */
    USER,

    /** The app left the foreground: a temporary chat does not survive that. */
    BACKGROUND,

    /** The socket closed under it (network, server restart): the server threw the session away, there is nothing to resume. */
    CONNECTION_LOST,

    /** Could not connect at all. the next use tries again. */
    UNREACHABLE,

    /** The server answered `ready` without `ephemeral: true`: it would SAVE this chat, so nothing was sent. */
    SERVER_CANNOT,

    /** The server answered the hello with an error instead of `ready` (its code is in [TemporaryChatState.errorCode]). */
    REFUSED,
}
