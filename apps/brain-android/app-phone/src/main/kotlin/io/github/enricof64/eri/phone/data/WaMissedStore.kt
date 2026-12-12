// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.WaMissed
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject

/**
 * WhatsApp's missed calls seen in WhatsApp's own notifications (SPEC §895). OFF until the person turns it on AND grants
 * notification access; kept on the phone only (name, time, video or not — never a message), at most [MAX] and [KEEP_DAYS] days.
 */
class WaMissedStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_wa_missed", Context.MODE_PRIVATE)
    private val lock = Any()

    /** Bumped on every change: Recenti reloads when it moves. */
    private val _changes = MutableStateFlow(0)
    val changes: StateFlow<Int> = _changes

    var enabled: Boolean
        get() = runCatching { prefs.getBoolean("enabled", false) }.getOrDefault(false)
        set(v) { runCatching { prefs.edit { putBoolean("enabled", v) } }; _changes.value++ }

    private fun read(): MutableList<WaMissed.Event> = runCatching {
        val a = JSONArray(prefs.getString("events", "[]"))
        MutableList(a.length()) { i ->
            val o = a.getJSONObject(i)
            WaMissed.Event(o.getString("k"), o.getString("n"), o.optBoolean("v"), o.getLong("t"), o.optString("p", "com.whatsapp"))
        }
    }.getOrElse { mutableListOf() }

    private fun write(list: List<WaMissed.Event>) {
        val a = JSONArray()
        list.forEach { e -> a.put(JSONObject().put("k", e.key).put("n", e.name).put("v", e.video).put("t", e.atMillis).put("p", e.pkg)) }
        runCatching { prefs.edit { putString("events", a.toString()) } }
    }

    /** Adds one call (the same notification posted twice adds nothing); older ones fall away. */
    fun add(e: WaMissed.Event, now: Long = System.currentTimeMillis()) {
        synchronized(lock) {
            val l = read()
            if (l.any { it.key == e.key }) return
            l += e
            val keep = l.filter { now - it.atMillis < KEEP_DAYS * 86_400_000L }.sortedByDescending { it.atMillis }.take(MAX)
            write(keep)
        }
        _changes.value++
    }

    /** The rows for Recenti: nothing while the feature is off. */
    fun recents(): List<RecentCall> = if (!enabled) emptyList() else synchronized(lock) { read() }.map { it.toRecentCall() }

    fun remove(ids: Collection<Long>) {
        synchronized(lock) { write(read().filter { it.toRecentCall().id !in ids }) }
        _changes.value++
    }

    fun clear() { synchronized(lock) { write(emptyList()) }; _changes.value++ }

    companion object {
        const val MAX = 200
        const val KEEP_DAYS = 60
    }
}
