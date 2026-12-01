// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.offline

/** Where a turn goes. */
enum class ChatRoute {
    SERVER,
    /** The phone's model, with the brain cache. */
    LOCAL,
    /** Offline and nothing local to answer with: say how to get it. */
    LOCAL_NOT_INSTALLED,
    LOCAL_NO_MODEL,
}
