// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ReadAloudControllerTest {
    private class FakeOut : SpeechOut {
        val spoken = mutableListOf<String>()
        var stops = 0
        val callbacks = mutableListOf<() -> Unit>()
        override fun speak(text: String, onDone: () -> Unit) { spoken += text; callbacks += onDone }
        override fun stop() { stops++ }
    }

    @Test fun tapStartsAndTapAgainStops() {
        val out = FakeOut(); val c = ReadAloudController(out)
        c.toggle("a", "**Hello** world")
        assertEquals("a", c.playing.value); assertEquals(listOf("Hello world"), out.spoken)
        c.toggle("a", "Hello")
        assertNull(c.playing.value); assertEquals(1, out.stops)
    }

    @Test fun anotherAnswerReplacesAndStaleDoneIsIgnored() {
        val out = FakeOut(); val c = ReadAloudController(out)
        c.toggle("a", "one"); c.toggle("b", "two")
        assertEquals("b", c.playing.value)
        out.callbacks[0]() // the replaced utterance reports late
        assertEquals("b", c.playing.value)
        out.callbacks[1]()
        assertNull(c.playing.value)
    }

    @Test fun stopWithNothingPlayingTouchesNothing() {
        val out = FakeOut(); ReadAloudController(out).stop()
        assertEquals(0, out.stops)
    }

    @Test fun nothingToSpeakPlaysNothing() {
        val out = FakeOut(); val c = ReadAloudController(out)
        c.toggle("a", "```code```")
        assertNull(c.playing.value); assertEquals(emptyList(), out.spoken)
    }
}
