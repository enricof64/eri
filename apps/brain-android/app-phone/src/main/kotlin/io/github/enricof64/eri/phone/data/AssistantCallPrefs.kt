// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.appsettings.AppSettingsBinding
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import io.github.enricof64.eri.shared.net.lowdata.DataSaver
import io.github.enricof64.eri.shared.push.SeenCalls
import io.github.enricof64.eri.shared.push.AssistantCalls
import io.github.enricof64.eri.shared.push.UrgentCall
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The assistant's calls and card (SPEC 1005/1006), as this phone knows them:
 * - «Let <name> call me» (`assistant_calls_enabled`) and «Contact card» (`assistant_contact_enabled`): the person's choices, so on the
 *   server, with this offline copy (same mirror as the spam lookup). Both off by default.
 * - «Save data on calls»: Auto / On / Off, this phone only (it depends on this phone's link), default Auto.
 */
class AssistantCallPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_assistant_calls", Context.MODE_PRIVATE)
    private val _calls = MutableStateFlow(prefs.getBoolean(K_CALLS, false))
    private val _card = MutableStateFlow(prefs.getBoolean(K_CARD, false))
    private val _saver = MutableStateFlow(DataSaver.parse(prefs.getString(K_SAVER, null)))

    val callsOn: StateFlow<Boolean> = _calls.asStateFlow()
    val cardOn: StateFlow<Boolean> = _card.asStateFlow()
    val dataSaver: StateFlow<DataSaver> = _saver.asStateFlow()

    /** Called with the field name after a change made here (the mirror then sends it to the server). */
    var onUserChange: ((String) -> Unit)? = null

    fun setCalls(v: Boolean) { prefs.edit { putBoolean(K_CALLS, v) }; _calls.value = v; onUserChange?.invoke(AppSettingsFields.ASSISTANT_CALLS_ENABLED) }
    fun setCard(v: Boolean) { prefs.edit { putBoolean(K_CARD, v) }; _card.value = v; onUserChange?.invoke(AppSettingsFields.ASSISTANT_CONTACT_ENABLED) }
    fun setDataSaver(v: DataSaver) { prefs.edit { putString(K_SAVER, v.name) }; _saver.value = v }

    val binding = object : AppSettingsBinding {
        override fun local(into: AppSettingsValues) = into.copy(assistantCallsEnabled = _calls.value, assistantContactEnabled = _card.value)
        override fun localSet() = buildSet {
            if (prefs.contains(K_CALLS)) add(AppSettingsFields.ASSISTANT_CALLS_ENABLED)
            if (prefs.contains(K_CARD)) add(AppSettingsFields.ASSISTANT_CONTACT_ENABLED)
        }
        override fun apply(v: AppSettingsValues) {
            v.assistantCallsEnabled?.let { prefs.edit { putBoolean(K_CALLS, it) }; _calls.value = it }
            v.assistantContactEnabled?.let { prefs.edit { putBoolean(K_CARD, it) }; _card.value = it }
        }
    }

    private companion object { const val K_CALLS = "calls_on"; const val K_CARD = "card_on"; const val K_SAVER = "data_saver" }
}

/** The ids of the rings this phone has seen, on disk, so a redelivered push cannot ring twice (at most [UrgentCall.SEEN_MAX], none older than a day). */
class PersistentAssistantSeen(context: Context) : SeenCalls {
    private val prefs = context.applicationContext.getSharedPreferences("phone_assistant_call_seen", Context.MODE_PRIVATE)

    @Synchronized
    override fun claim(callId: String, nowMs: Long): Boolean {
        val seen = LinkedHashMap<String, Long>()
        for (part in prefs.getString("ids", "").orEmpty().split(',')) {
            val i = part.indexOf(':'); if (i <= 0) continue
            val at = part.substring(i + 1).toLongOrNull() ?: continue
            val id = part.substring(0, i)
            if (AssistantCalls.validId(id) && nowMs - at <= UrgentCall.SEEN_FOR_MS) seen[id] = at
        }
        if (seen.containsKey(callId)) return false
        seen[callId] = nowMs
        while (seen.size > UrgentCall.SEEN_MAX) seen.remove(seen.keys.first())
        prefs.edit(commit = true) { putString("ids", seen.entries.joinToString(",") { "${it.key}:${it.value}" }) }
        return true
    }
}

