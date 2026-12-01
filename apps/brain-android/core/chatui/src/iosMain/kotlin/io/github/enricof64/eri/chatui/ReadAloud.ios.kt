// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember

@Composable
actual fun rememberReadAloud(): ReadAloud? {
    val out = rememberSpeechOut() ?: return null
    return remember(out) { SharedIosReadAloud.of(out) }
}

/** One controller per process: only one answer plays at a time, across chats. */
private object SharedIosReadAloud {
    private var controller: ReadAloudController? = null
    fun of(out: SpeechOut): ReadAloudController = controller ?: ReadAloudController(out).also { controller = it }
}
