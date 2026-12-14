// SPDX-License-Identifier: MPL-2.0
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
