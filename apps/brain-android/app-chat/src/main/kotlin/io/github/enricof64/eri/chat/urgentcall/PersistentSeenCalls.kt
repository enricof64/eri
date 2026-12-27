// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.shared.push.SeenCalls
import io.github.enricof64.eri.shared.push.UrgentCall

/**
 * The call ids this phone has already been rung for, kept on disk so that a replayed push (or one redelivered after the process
 * died) cannot ring twice. One string `id:time,id:time` in a private preference file; at most [UrgentCall.SEEN_MAX] ids, none older
 * than a day. Reading and writing are injected so the logic is plain JUnit (see `PersistentSeenCallsTest`).
 */
class PersistentSeenCalls(private val read: () -> String, private val write: (String) -> Unit) : SeenCalls {
    @Synchronized
    override fun claim(callId: String, nowMs: Long): Boolean {
        val seen = decode(read(), nowMs)
        if (seen.containsKey(callId)) return false
        seen[callId] = nowMs
        while (seen.size > UrgentCall.SEEN_MAX) seen.remove(seen.keys.first())
        write(encode(seen))
        return true
    }

    companion object {
        fun decode(raw: String, nowMs: Long): LinkedHashMap<String, Long> {
            val out = LinkedHashMap<String, Long>()
            for (part in raw.split(',')) {
                val i = part.indexOf(':')
                if (i <= 0) continue
                val id = part.substring(0, i)
                val at = part.substring(i + 1).toLongOrNull() ?: continue
                if (UrgentCall.validId(id) && nowMs - at <= UrgentCall.SEEN_FOR_MS) out[id] = at
            }
            return out
        }

        fun encode(seen: Map<String, Long>): String = seen.entries.joinToString(",") { "${it.key}:${it.value}" }

        fun of(context: Context): PersistentSeenCalls {
            val prefs = context.applicationContext.getSharedPreferences("urgent_call_seen", Context.MODE_PRIVATE)
            return PersistentSeenCalls({ prefs.getString("ids", "").orEmpty() }, { prefs.edit(commit = true) { putString("ids", it) } })
        }
    }
}
