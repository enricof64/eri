// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import io.github.enricof64.eri.shared.assist.voice.VoiceVolume

/**
 * «Volume della voce» of the pill (SPEC brain-assist §897): this phone's choice, read when a pill session opens
 * and by every cue. Default: the assistant volume.
 */
class VoiceVolumeStore private constructor(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("brain_voice_output", Context.MODE_PRIVATE)

    var mode: VoiceVolume
        get() = VoiceVolume.from(prefs.getString(KEY, null))
        set(v) = prefs.edit { putString(KEY, v.key) }

    companion object {
        private const val KEY = "volume_stream"

        @Volatile private var instance: VoiceVolumeStore? = null
        fun get(context: Context): VoiceVolumeStore =
            instance ?: synchronized(this) { instance ?: VoiceVolumeStore(context).also { instance = it } }
    }
}
