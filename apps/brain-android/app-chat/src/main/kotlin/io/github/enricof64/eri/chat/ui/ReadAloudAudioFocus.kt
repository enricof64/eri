// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import io.github.enricof64.eri.chatui.ReadAloudFocus

/** Transient audio focus for the per-message read-aloud: other media duck or pause, and losing it (a call, another player) stops the reading. */
internal class ReadAloudAudioFocus(context: Context, private val onLost: () -> Unit) : ReadAloudFocus {
    private val am = context.getSystemService(AudioManager::class.java)
    private var request: AudioFocusRequest? = null

    override fun acquire() {
        if (am == null || request != null) return
        val r = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
            )
            .setOnAudioFocusChangeListener { change ->
                if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) onLost()
            }
            .build()
        request = r
        runCatching { am.requestAudioFocus(r) }
    }

    override fun release() {
        val r = request ?: return
        request = null
        runCatching { am?.abandonAudioFocusRequest(r) }
    }
}
