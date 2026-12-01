// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Earcons (SPEC brain-assist §41): short voice cues the assistant pill plays
 * when it opens, when a request is sent, when it is done and on errors. The
 * pack is the server's (`EARCONS_DIR`), offered only to the people allowed to
 * use it; [enabled] is the person's own choice (default off).
 */
@Serializable
data class EarconsView(
    val available: Boolean = false,
    val enabled: Boolean = false,
    val pack: EarconPack? = null,
)

@Serializable
data class EarconPack(
    val name: String = "",
    /** Changes when the manifest or any file changes. */
    val version: String = "",
    /** Event (`greet`, `ack`, `done`, `error`) → the files to pick from at random. */
    val events: Map<String, List<EarconFile>> = emptyMap(),
) {
    /** Every file of the pack, once; names that could leave the pack's folder are dropped. */
    val files: List<EarconFile> get() = events.values.flatten().filter { isSafeName(it.file) }.distinctBy { it.file }

    /** The files of one event (`greet`, `ack`, `done`, `error`). */
    fun filesFor(event: String): List<EarconFile> = events[event].orEmpty().filter { isSafeName(it.file) }

    companion object {
        private val SAFE = Regex("^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")

        /** A plain file name (the server serves only those): never a path. */
        fun isSafeName(name: String): Boolean = SAFE.matches(name) && ".." !in name
    }
}

@Serializable
data class EarconFile(
    val file: String,
    val size: Long = 0,
    val sha256: String = "",
    /**
     * Parts of the day this file is meant for (`morning`, `afternoon`,
     * `evening`, `night`; manifest `when`). Empty = any time. Older servers
     * never send it: every file is then good at any hour.
     */
    @SerialName("when")
    val dayParts: List<String> = emptyList(),
)
