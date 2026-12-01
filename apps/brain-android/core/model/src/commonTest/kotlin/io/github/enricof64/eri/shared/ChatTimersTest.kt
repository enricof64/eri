// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.history.ChatTimers
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** In-chat timers (SPEC §33): wire format and countdown logic. */
class ChatTimersTest {

    private val pasta = ChatTimer(id = "tmr_1", label = "Pasta", durationS = 540, startedAt = 1000.0,
        endsAt = 1540.0, remainingS = 540, state = ChatTimer.RUNNING, phone = true)

    @Test fun decodesTheServerShapes() {
        val done = WsCodec.decodeServer("""{"type":"done","turn_id":"t","timers":[{"id":"tmr_1","label":"Pasta",
            "duration_s":540,"started_at":1000.5,"ends_at":1540.5,"remaining_s":539,"state":"running","phone":null,
            "conversation_id":"c","message_id":null,"server_now":1001.0,"future":1}]}""")
        val t = (done as ServerMessage.Done).timers.single()
        assertEquals("Pasta", t.label)
        assertEquals(null, t.phone)
        val live = WsCodec.decodeServer("""{"type":"timer","turn_id":"t","timer":{"id":"tmr_2","state":"paused"}}""")
        assertEquals("tmr_2", (live as ServerMessage.TimerUpdated).timer.id)
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(), """{"id":"a","timers":[{"id":"x"}]}""")
        assertEquals(ChatTimer.DONE, m.timers.single().state)
        // older servers: no timers at all
        assertTrue((WsCodec.decodeServer("""{"type":"done","turn_id":"t"}""") as ServerMessage.Done).timers.isEmpty())
    }

    @Test fun countdownFromTheServerEndTime() {
        assertEquals(540, ChatTimers.remaining(pasta, 1000.0))
        assertEquals(1, ChatTimers.remaining(pasta, 1539.2))
        assertEquals(ChatTimer.RUNNING, ChatTimers.state(pasta, 1539.9))
        assertEquals(ChatTimer.DONE, ChatTimers.state(pasta, 1540.0))
        assertEquals(1f, ChatTimers.progress(pasta, 2000.0))
        assertEquals(0.5f, ChatTimers.progress(pasta, 1270.0), 0.01f)
        val paused = pasta.copy(state = ChatTimer.PAUSED, endsAt = null, remainingS = 100)
        assertEquals(100, ChatTimers.remaining(paused, 9999.0))
        assertTrue(ChatTimers.cancellable(paused, 9999.0))
        assertFalse(ChatTimers.cancellable(pasta, 2000.0))
    }

    @Test fun clockFormat() {
        assertEquals("9:00", ChatTimers.clock(540))
        assertEquals("0:05", ChatTimers.clock(5))
        assertEquals("1:05:09", ChatTimers.clock(3909))
    }

    @Test fun mergeReplacesById() {
        val other = pasta.copy(id = "tmr_2", label = "Sugo")
        val merged = ChatTimers.merge(listOf(pasta, other), listOf(pasta.copy(state = ChatTimer.CANCELLED)))
        assertEquals(listOf(ChatTimer.CANCELLED, ChatTimer.RUNNING), merged.map { it.state })
        assertEquals(3, ChatTimers.merge(merged, listOf(pasta.copy(id = "tmr_3"))).size)
    }
}
