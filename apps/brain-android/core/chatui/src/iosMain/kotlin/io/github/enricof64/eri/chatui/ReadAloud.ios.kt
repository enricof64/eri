// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages

/**
 * ERI's own voice from the server (the live voice chat's TTS, streamed piece by piece, SPEC §853.7) when the screen gives a way
 * to fetch it ([LocalServerSpeech]), as Android does; the device's voice (`AVSpeechSynthesizer`) when it does not (a fixture, no
 * profile) and for what the server cannot render.
 */
@Composable
actual fun rememberReadAloud(): ReadAloud? {
    val out = rememberSpeechOut() ?: return null
    val serverSpeech = LocalServerSpeech.current ?: return remember(out) { SharedIosReadAloud.of(out) }
    val scope = rememberCoroutineScope()
    val lang = remember { NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2)?.lowercase()?.takeIf { it.length == 2 } }
    val readAloud = remember(out, scope, serverSpeech) {
        ServerReadAloud(scope = scope, fetch = { text -> serverSpeech(text, lang) }, player = IosSpeechPlayback(), fallback = out)
    }
    // leaving the screen silences it; nothing keeps playing in the background
    DisposableEffect(readAloud) { onDispose { readAloud.stop(); readAloud.release() } }
    return readAloud
}

/** One controller per process: only one answer plays at a time, across chats. */
private object SharedIosReadAloud {
    private var controller: ReadAloudController? = null
    fun of(out: SpeechOut): ReadAloudController = controller ?: ReadAloudController(out).also { controller = it }
}
