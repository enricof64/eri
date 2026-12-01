// SPDX-License-Identifier: AGPL-3.0-only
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

/** «Rifiuta con messaggio» texts (SPEC §189.20): the person's, on the server; empty = the app's three. */
class ReplyStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_replies", Context.MODE_PRIVATE)
    private val ser = kotlinx.serialization.builtins.ListSerializer(String.serializer())
    private val _list = MutableStateFlow(read())
    val list: StateFlow<List<String>> = _list.asStateFlow()
    var onUserChange: (() -> Unit)? = null

    private fun read(): List<String> = prefs.getString(KEY, null)?.let { runCatching { Json.decodeFromString(ser, it) }.getOrNull() } ?: emptyList()
    private fun write(v: List<String>) { prefs.edit { putString(KEY, Json.encodeToString(ser, v)) }; _list.value = v }

    fun set(v: List<String>) { write(io.github.enricof64.eri.phone.domain.ReplyTemplates.clean(v)); onUserChange?.invoke() }

    val binding = object : AppSettingsBinding {
        override fun local(into: AppSettingsValues) = into.copy(phoneReplyTemplates = _list.value)
        override fun localSet() = if (prefs.contains(KEY)) setOf(AppSettingsFields.PHONE_REPLY_TEMPLATES) else emptySet()
        override fun apply(v: AppSettingsValues) { v.phoneReplyTemplates?.let { write(it) } }
    }

    private companion object { const val KEY = "list" }
}

/**
 * Automatic recording rules (SPEC §189.21): device-bound like the recorder switch (Shizuku
 * is this phone's), so local. [chosen] = match keys of the contacts marked «Registra sempre».
 */
class RecordPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_autorecord", Context.MODE_PRIVATE)
    private val _mode = MutableStateFlow(io.github.enricof64.eri.phone.domain.AutoRecordMode.of(prefs.getString("mode", null)))
    val mode: StateFlow<io.github.enricof64.eri.phone.domain.AutoRecordMode> = _mode.asStateFlow()
    private val _chosen = MutableStateFlow(prefs.getStringSet("chosen", emptySet()).orEmpty().toSet())
    val chosen: StateFlow<Set<String>> = _chosen.asStateFlow()

    fun setMode(m: io.github.enricof64.eri.phone.domain.AutoRecordMode) { prefs.edit { putString("mode", m.wire) }; _mode.value = m }

    fun setChosen(numbers: List<String>, on: Boolean) {
        val keys = numbers.mapNotNull { ChannelChoices.keyOf(it) }
        val v = if (on) _chosen.value + keys else _chosen.value - keys.toSet()
        prefs.edit { putStringSet("chosen", v) }; _chosen.value = v
    }

    fun isChosen(numbers: List<String>) = numbers.mapNotNull { ChannelChoices.keyOf(it) }.any { it in _chosen.value }
}

/**
 * Per-app choice for recording other apps' calls (SPEC §189.27): ask / always / never, by
 * package. Device-bound (Shizuku is this phone's), off path by default (unknown apps = never).
 */
class VoipPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_voip", Context.MODE_PRIVATE)
    private val _map = MutableStateFlow(read())
    val map: StateFlow<Map<String, String>> = _map.asStateFlow()

    /** The VoIP monitor runs only when the person turned it on (default off: no notifications at all). */
    var enabled: Boolean
        get() = prefs.getBoolean("enabled", false)
        set(v) { prefs.edit { putBoolean("enabled", v) } }

    private fun read(): Map<String, String> =
        prefs.getString("m", null)?.let { runCatching { ChannelStore.Codec.decode(it) }.getOrNull() } ?: emptyMap()

    fun set(pkg: String, pref: io.github.enricof64.eri.phone.domain.VoipPref) {
        val m = _map.value.toMutableMap()
        if (pref == io.github.enricof64.eri.phone.domain.VoipPref.ASK && pkg !in io.github.enricof64.eri.phone.domain.VoipApps.KNOWN) m.remove(pkg) else m[pkg] = pref.wire
        prefs.edit { putString("m", ChannelStore.Codec.encode(m)) }; _map.value = m
    }
}
