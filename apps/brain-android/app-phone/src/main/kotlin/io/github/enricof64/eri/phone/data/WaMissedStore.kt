// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.WaCalls
import io.github.enricof64.eri.phone.domain.WaMissed
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject

/**
 * WhatsApp's calls seen in WhatsApp's own notifications: missed (SPEC §895), answered and placed (SPEC §1009). OFF until the
 * person turns it on AND grants notification access; kept on the phone only (name, time, duration, video or not — never a
 * message), at most [MAX] and [KEEP_DAYS] days. Calls in progress are followed by [WaCalls.Tracker], whose state is kept
 * here so a restart of the process in the middle of a call does not lose it.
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
            WaMissed.Event(
                o.getString("k"), o.getString("n"), o.optBoolean("v"), o.getLong("t"), o.optString("p", "com.whatsapp"),
                runCatching { WaMissed.Kind.valueOf(o.optString("i", "MISSED")) }.getOrDefault(WaMissed.Kind.MISSED), o.optLong("d", 0),
            )
        }
    }.getOrElse { mutableListOf() }

    private fun write(list: List<WaMissed.Event>) {
        val a = JSONArray()
        list.forEach { e -> a.put(JSONObject().put("k", e.key).put("n", e.name).put("v", e.video).put("t", e.atMillis).put("p", e.pkg).put("i", e.kind.name).put("d", e.durationSeconds)) }
        runCatching { prefs.edit { putString("events", a.toString()) } }
    }

    private fun addLocked(list: MutableList<WaMissed.Event>, e: WaMissed.Event, now: Long) {
        if (list.any { it.key == e.key }) return
        list += e
    }

    private fun trim(l: List<WaMissed.Event>, now: Long) =
        WaCalls.dedupe(l).filter { now - it.atMillis < KEEP_DAYS * 86_400_000L }.take(MAX)

    /** Adds one call (the same notification posted twice adds nothing); older ones fall away. */
    fun add(e: WaMissed.Event, now: Long = System.currentTimeMillis()) {
        synchronized(lock) {
            val l = read()
            addLocked(l, e, now)
            write(trim(l, now))
        }
        _changes.value++
    }

    private fun loadTracker(): WaCalls.Tracker = runCatching {
        val o = JSONObject(prefs.getString("tracker", "{}"))
        val ss = o.optJSONArray("s") ?: JSONArray()
        val rs = o.optJSONObject("r") ?: JSONObject()
        WaCalls.Tracker(
            List(ss.length()) { i ->
                val j = ss.getJSONObject(i)
                WaCalls.Session(j.getString("k"), j.getString("p"), j.getString("n"), j.optBoolean("v"), j.getLong("t"),
                    j.optBoolean("a"), j.optBoolean("r"), j.getLong("l"))
            },
            rs.keys().asSequence().associateWith { rs.getLong(it) },
        )
    }.getOrElse { WaCalls.Tracker() }

    private fun saveTracker(t: WaCalls.Tracker) {
        val s = JSONArray()
        t.sessions.forEach { x ->
            s.put(JSONObject().put("k", x.sbnKey).put("p", x.pkg).put("n", x.name).put("v", x.video).put("t", x.startedAt)
                .put("a", x.answered).put("r", x.received).put("l", x.lastSeen))
        }
        val r = JSONObject().also { o -> t.rings.forEach { (k, v) -> o.put(k, v) } }
        runCatching { prefs.edit { putString("tracker", JSONObject().put("s", s).put("r", r).toString()) } }
    }

    /** A WhatsApp call notification (ringing or in progress) was posted: follow it. */
    fun signal(sbnKey: String, s: WaCalls.Signal, now: Long = System.currentTimeMillis()) {
        synchronized(lock) {
            val t = loadTracker()
            val done = t.onSignal(sbnKey, s, now)
            saveTracker(t)
            if (done.isNotEmpty()) { val l = read(); done.forEach { addLocked(l, it, now) }; write(trim(l, now)) }
        }
        _changes.value++
    }

    /** A WhatsApp call notification went away: if it was a call in progress, it is over and is kept. */
    fun removed(sbnKey: String, now: Long = System.currentTimeMillis()) {
        synchronized(lock) {
            val t = loadTracker()
            val e = t.onRemoved(sbnKey, now) ?: return
            saveTracker(t)
            val l = read(); addLocked(l, e, now); write(trim(l, now))
        }
        _changes.value++
    }

    /** The rows for Recenti: nothing while the feature is off. */
    fun recents(): List<RecentCall> = if (!enabled) emptyList() else synchronized(lock) { read() }.let { WaCalls.dedupe(it) }.map { it.toRecentCall() }

    fun remove(ids: Collection<Long>) {
        synchronized(lock) { write(read().filter { it.toRecentCall().id !in ids }) }
        _changes.value++
    }

    fun clear() { synchronized(lock) { write(emptyList()) }; _changes.value++ }

    /** Switched off: forget what was being followed, so a half-seen call is not completed later. */
    fun forgetInProgress() { synchronized(lock) { runCatching { prefs.edit { remove("tracker") } } } }

    companion object {
        const val MAX = 200
        const val KEEP_DAYS = 60
    }
}
