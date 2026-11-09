package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.appsettings.AppSettingsBinding
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.ChannelChoices
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json

/**
 * «Chiama con» per contact (SPEC §188.4): the person's choice, so it lives on the
 * server (`phone_contact_channels` in `/v1/app/settings`, §182.1 web first) and
 * this is the offline copy. Without a profile it simply stays on the phone.
 */
class ChannelStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_channels", Context.MODE_PRIVATE)
    private val _choices = MutableStateFlow(read())
    val choices: StateFlow<Map<String, String>> = _choices.asStateFlow()

    /** Called after a user edit (the container wires it to AppSettingsMirror.changed). */
    var onUserChange: (() -> Unit)? = null

    private fun read(): Map<String, String> =
        prefs.getString(KEY, null)?.let { runCatching { Codec.decode(it) }.getOrNull() } ?: emptyMap()

    private fun write(m: Map<String, String>) {
        prefs.edit { putString(KEY, Codec.encode(m)) }
        _choices.value = m
    }

    fun channelFor(numbers: List<String>): CallChannel = ChannelChoices.channelFor(_choices.value, numbers)

    fun set(numbers: List<String>, channel: CallChannel) {
        write(ChannelChoices.set(_choices.value, numbers, channel))
        onUserChange?.invoke()
    }

    val isSet: Boolean get() = prefs.contains(KEY)

    /** The mirror of `/v1/app/settings`. */
    val binding = object : AppSettingsBinding {
        override fun local(into: AppSettingsValues) = into.copy(phoneContactChannels = _choices.value)
        override fun localSet() = if (isSet) setOf(AppSettingsFields.PHONE_CONTACT_CHANNELS) else emptySet()
        override fun apply(v: AppSettingsValues) { v.phoneContactChannels?.let { write(it) } }
    }

    object Codec {
        private val json = Json { ignoreUnknownKeys = true }
        private val ser = MapSerializer(String.serializer(), String.serializer())
        fun encode(m: Map<String, String>): String = json.encodeToString(ser, m)
        fun decode(s: String): Map<String, String> = json.decodeFromString(ser, s)
    }

    private companion object { const val KEY = "choices" }
}
