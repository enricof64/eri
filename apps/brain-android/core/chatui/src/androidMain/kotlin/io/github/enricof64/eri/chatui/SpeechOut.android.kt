// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import android.content.Context
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import java.util.Locale
import java.util.UUID

/** `TextToSpeech` of the device (nothing leaves the phone). The language is the device's at every call; a new text flushes the old one. */
private class AndroidSpeechOut(context: Context) : SpeechOut {
    @Volatile private var ready = false
    private val done = HashMap<String, () -> Unit>()
    private val tts: TextToSpeech = TextToSpeech(context.applicationContext) { status -> ready = status == TextToSpeech.SUCCESS }

    init {
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {}
            override fun onDone(utteranceId: String?) = finish(utteranceId)
            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) = finish(utteranceId)
            override fun onStop(utteranceId: String?, interrupted: Boolean) = finish(utteranceId)
        })
    }

    private fun finish(id: String?) {
        val cb = synchronized(done) { done.remove(id) } ?: return
        cb()
    }

    override fun speak(text: String, onDone: () -> Unit) {
        if (!ready) return
        tts.language = Locale.getDefault()
        val id = UUID.randomUUID().toString()
        synchronized(done) { done[id] = onDone }
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, id)
    }

    override fun stop() { if (ready) tts.stop() }

    fun shutdown() { runCatching { tts.shutdown() } }
}

@Composable
actual fun rememberSpeechOut(): SpeechOut? {
    val context = LocalContext.current
    val out = remember { AndroidSpeechOut(context) }
    DisposableEffect(out) { onDispose { out.shutdown() } }
    return out
}
