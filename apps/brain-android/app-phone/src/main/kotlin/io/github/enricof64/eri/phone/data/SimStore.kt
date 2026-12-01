// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.phone.domain.ChannelChoices
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The default SIM per contact (SPEC §189.9). Same shape as «Chiama con» (key = the
 * number's last 9 digits) but kept ON THE PHONE: a PhoneAccount id means nothing on
 * another phone (§182.1, device-bound settings).
 */
class SimStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_sims", Context.MODE_PRIVATE)
    private val _choices = MutableStateFlow(read())
    val choices: StateFlow<Map<String, String>> = _choices.asStateFlow()

    private fun read(): Map<String, String> =
        prefs.getString(KEY, null)?.let { runCatching { ChannelStore.Codec.decode(it) }.getOrNull() } ?: emptyMap()

    fun simFor(numbers: List<String>): String? =
        numbers.firstNotNullOfOrNull { n -> ChannelChoices.keyOf(n)?.let { _choices.value[it] } }

    /** [simId] null = back to the system's choice. */
    fun set(numbers: List<String>, simId: String?) {
        val m = _choices.value.toMutableMap()
        numbers.mapNotNull { ChannelChoices.keyOf(it) }.forEach { if (simId == null) m.remove(it) else m[it] = simId }
        prefs.edit { putString(KEY, ChannelStore.Codec.encode(m)) }
        _choices.value = m
    }

    private companion object { const val KEY = "choices" }
}
