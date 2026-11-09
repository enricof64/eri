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
 * «Chiama con» per contact (SPEC §189.4): the person's choice, so it lives on the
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

/**
 * «Cerca online i numeri sconosciuti» (SPEC §189.12): the person's choice, so on the server
 * (`phone_spam_lookup`, §182.1), with this offline copy. Off by default.
 */
class SpamPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_spam", Context.MODE_PRIVATE)
    private val _on = MutableStateFlow(prefs.getBoolean(KEY, false))
    val on: StateFlow<Boolean> = _on.asStateFlow()
    var onUserChange: (() -> Unit)? = null

    fun set(v: Boolean) { write(v); onUserChange?.invoke() }
    private fun write(v: Boolean) { prefs.edit { putBoolean(KEY, v) }; _on.value = v }

    val binding = object : AppSettingsBinding {
        override fun local(into: AppSettingsValues) = into.copy(phoneSpamLookup = _on.value)
        override fun localSet() = if (prefs.contains(KEY)) setOf(AppSettingsFields.PHONE_SPAM_LOOKUP) else emptySet()
        override fun apply(v: AppSettingsValues) { v.phoneSpamLookup?.let { write(it) } }
    }

    private companion object { const val KEY = "on" }
}

/** The last lookups, per number key, so Recenti can show «probabile spam» without asking again. */
class LookupCache(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_lookups", Context.MODE_PRIVATE)
    private val _map = MutableStateFlow(read())
    val map: StateFlow<Map<String, String>> = _map.asStateFlow()

    private fun read(): Map<String, String> =
        prefs.getString("m", null)?.let { runCatching { ChannelStore.Codec.decode(it) }.getOrNull() } ?: emptyMap()

    /** [verdict] of [number]; at most 300 numbers kept (oldest dropped by insertion order). */
    fun put(number: String, verdict: String) {
        val k = ChannelChoices.keyOf(number) ?: return
        val m = LinkedHashMap(_map.value); m.remove(k); m[k] = verdict
        while (m.size > 300) m.remove(m.keys.first())
        prefs.edit { putString("m", ChannelStore.Codec.encode(m)) }
        _map.value = m
    }

    fun of(number: String): String? = ChannelChoices.keyOf(number)?.let { _map.value[it] }
}
