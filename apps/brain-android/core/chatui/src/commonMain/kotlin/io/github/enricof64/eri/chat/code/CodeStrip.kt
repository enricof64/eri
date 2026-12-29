// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.code

import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus

/**
 * The «agents at work» strip of the Code home: the sessions that run, queue or wait for an approval, taken from the
 * list the home already holds (no extra request). Mirrored terminal sessions are left out. Waiting first, then
 * running, then queued; at most [max] tiles, the true counts kept. Pure; the composable only draws it.
 */
object CodeStrip {
    data class View(val running: Int, val waiting: Int, val queued: Int, val tiles: List<CodeSession>, val more: Int) {
        val total: Int get() = running + waiting + queued
    }

    private fun rank(status: String): Int = when (status) {
        CodeStatus.WAITING_APPROVAL -> 0
        CodeStatus.RUNNING, CodeStatus.STARTING -> 1
        else -> 2
    }

    fun of(sessions: List<CodeSession>, max: Int = 6): View? {
        val act = sessions.filter { !it.isCli && CodeStatus.isActive(it.status) }
            .sortedWith(compareBy<CodeSession> { rank(it.status) }.thenByDescending { it.updated })
        if (act.isEmpty()) return null
        fun n(k: Int) = act.count { rank(it.status) == k }
        return View(running = n(1), waiting = n(0), queued = n(2), tiles = act.take(max), more = (act.size - max).coerceAtLeast(0))
    }
}
