// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.net.SpeechClip
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SpeechPiecesTest {
    @Test fun shortTextIsOnePiece() = assertEquals(listOf("Hello there."), SpeechPieces.split("Hello there."))

    @Test fun emptyIsNoPieces() = assertEquals(emptyList(), SpeechPieces.split("   "))

    @Test fun firstPieceIsShortAndNothingIsLost() {
        val long = "This is a very long first sentence with many words, and it keeps going on and on, " +
            "well past what we want for the first sound to start quickly, until it finally ends. Second one. Third one."
        val pieces = SpeechPieces.split(long)
        assertTrue(pieces.first().length <= SpeechPieces.FIRST_MAX, pieces.first())
        assertTrue(pieces.all { it.isNotBlank() && it.length <= SpeechPieces.MAX })
        assertEquals(long.split(' ').filter { it.isNotEmpty() }, pieces.joinToString(" ").split(' ').filter { it.isNotEmpty() })
    }

    @Test fun firstSentenceStandsAloneAndTheRestIsMerged() {
        assertEquals(listOf("One.", "Two. Three. Four."), SpeechPieces.split("One. Two. Three. Four."))
    }

    @Test fun decimalsAndDomainsAreNotSentenceEnds() {
        assertEquals(listOf("It costs 3.5 euro."), SpeechPieces.split("It costs 3.5 euro."))
    }

    @Test fun aWallOfTextWithoutPunctuationIsStillCutAtSpaces() {
        val wall = List(200) { "word" }.joinToString(" ")
        val pieces = SpeechPieces.split(wall)
        assertTrue(pieces.size > 2)
        assertTrue(pieces.all { it.length <= SpeechPieces.MAX && !it.startsWith(" ") && !it.endsWith(" ") })
        assertEquals(200, pieces.sumOf { it.split(' ').size })
    }

    @Test fun aTableStaysOnePieceWithItsLines() {
        val table = "| Year | Cost |\n|---|---|\n| 2027 | 5k |\n| 2028 | 6k |"
        val pieces = SpeechPieces.split("Here is the plan.\n$table\nThat is all.")
        assertEquals(listOf("Here is the plan.", "$table\nThat is all."), pieces)
    }

    @Test fun linesWithoutAStopAreSentenceEnds() {
        assertEquals(listOf("First item", "Second item Third item"), SpeechPieces.split("First item\nSecond item\nThird item"))
    }

    @Test fun urlsAreNotSpoken() = assertEquals("see now", SpeechText.plain("see https://example.com/a?b=1 now"))
}

@OptIn(ExperimentalCoroutinesApi::class)
class ServerReadAloudTest {
    private class FakePlayer : AudioPlayback {
        val started = mutableListOf<Int>()
        var written = 0
        var stops = 0
        var released = false
        var drainGate = CompletableDeferred<Unit>()
        override fun start(sampleRate: Int) { started += sampleRate }
        override fun write(pcm: ByteArray) { written += pcm.size }
        override suspend fun drain() { drainGate.await() }
        override fun stop() { stops++ }
        override fun release() { released = true }
    }

    private class FakeSystem : SpeechOut {
        val spoken = mutableListOf<String>()
        val done = mutableListOf<() -> Unit>()
        var stops = 0
        override fun speak(text: String, onDone: () -> Unit) { spoken += text; done += onDone }
        override fun stop() { stops++ }
    }

    private class FakeFocus : ReadAloudFocus {
        var held = false
        override fun acquire() { held = true }
        override fun release() { held = false }
    }

    private class Server {
        val gates = mutableMapOf<String, CompletableDeferred<SpeechClip>>()
        val cancelled = mutableListOf<String>()
        val asked = mutableListOf<String>()
        val tails = mutableMapOf<String, CompletableDeferred<SpeechClip>>()
        fun fetch(text: String): Flow<SpeechClip> = flow {
            asked += text
            try {
                emit(gates.getOrPut(text) { CompletableDeferred() }.await())
                tails[text]?.let { emit(it.await()) }   // a piece that goes on arriving after its first clip
            } catch (e: CancellationException) {
                cancelled += text
                throw e
            }
        }
        fun ok(text: String) { gates.getOrPut(text) { CompletableDeferred() }.complete(SpeechClip(ByteArray(480), 24_000)) }
        fun fail(text: String) { gates.getOrPut(text) { CompletableDeferred() }.completeExceptionally(IllegalStateException("down")) }
    }

    @Test fun idleLoadingPlayingIdle() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer(); val focus = FakeFocus()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, null, focus)
        assertEquals(ReadAloudPhase.IDLE, r.phase.value)
        r.toggle("a", "**Hello** world.")
        assertEquals("a", r.playing.value); assertEquals(ReadAloudPhase.LOADING, r.phase.value); assertTrue(focus.held)
        assertEquals(listOf("Hello world."), srv.asked)
        srv.ok("Hello world.")
        assertEquals(ReadAloudPhase.PLAYING, r.phase.value); assertEquals(listOf(24_000), player.started); assertEquals(480, player.written)
        player.drainGate.complete(Unit)
        assertNull(r.playing.value); assertEquals(ReadAloudPhase.IDLE, r.phase.value); assertTrue(!focus.held)
    }

    @Test fun nextPieceIsFetchedWhileTheFirstPlays() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, null)
        r.toggle("a", "One. Two. Three.")
        assertEquals(listOf("One.", "Two. Three."), srv.asked)   // both requested at once
        srv.ok("One."); assertEquals(1, player.started.size)
        srv.ok("Two. Three."); assertEquals(2, player.started.size)
        assertEquals(960, player.written)
        player.drainGate.complete(Unit); assertNull(r.playing.value)
    }

    @Test fun playbackStartsOnTheFirstClipNotTheWholePiece() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer()
        srv.tails["One."] = CompletableDeferred()   // the piece goes on arriving after its first clip
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, null)
        r.toggle("a", "One.")
        assertEquals(ReadAloudPhase.LOADING, r.phase.value)
        srv.ok("One.")
        assertEquals(ReadAloudPhase.PLAYING, r.phase.value); assertEquals(480, player.written)
        srv.tails.getValue("One.").complete(SpeechClip(ByteArray(480), 24_000))
        assertEquals(960, player.written); assertEquals(listOf(24_000), player.started)
    }

    @Test fun aPieceCutOffInTheMiddleContinuesWithTheNextOne() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer(); val system = FakeSystem()
        srv.tails["One."] = CompletableDeferred<SpeechClip>().also { it.completeExceptionally(IllegalStateException("cut")) }
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, system)
        r.toggle("a", "One. Two. Three.")
        srv.ok("One.")
        assertEquals(480, player.written)
        assertEquals(listOf("Two. Three."), system.spoken)   // not «One.» again
    }

    @Test fun tapAgainWhileLoadingStopsAndCancelsTheRequests() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer(); val focus = FakeFocus()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, null, focus)
        r.toggle("a", "One. Two.")
        r.toggle("a", "One. Two.")
        assertNull(r.playing.value); assertEquals(ReadAloudPhase.IDLE, r.phase.value)
        assertEquals(listOf("One.", "Two."), srv.cancelled.sorted()); assertTrue(player.stops >= 1); assertTrue(!focus.held)
        srv.ok("One.")   // a late answer plays nothing
        assertEquals(0, player.written)
    }

    @Test fun stopWhilePlayingSilencesAtOnce() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, null)
        r.toggle("a", "Hi."); srv.ok("Hi.")
        val before = player.stops
        r.stop()
        assertNull(r.playing.value); assertEquals(ReadAloudPhase.IDLE, r.phase.value); assertEquals(before + 1, player.stops)
    }

    @Test fun anotherAnswerReplacesTheCurrentOneAndStaleWorkIsIgnored() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, null)
        r.toggle("a", "Alpha."); srv.ok("Alpha.")
        val oldGate = player.drainGate
        player.drainGate = CompletableDeferred()
        r.toggle("b", "Beta.")
        assertEquals("b", r.playing.value); assertEquals(ReadAloudPhase.LOADING, r.phase.value)
        oldGate.complete(Unit)   // the replaced reading ends late: must not clear b
        assertEquals("b", r.playing.value)
        srv.ok("Beta."); player.drainGate.complete(Unit)
        assertNull(r.playing.value)
    }

    @Test fun serverDownFallsBackToTheSystemVoice() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer(); val system = FakeSystem()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, system)
        r.toggle("a", "One. Two.")
        srv.fail("One.")
        assertEquals(listOf("One. Two."), system.spoken); assertEquals("a", r.playing.value)
        assertEquals(0, player.written)
        system.done[0]()
        assertNull(r.playing.value)
    }

    @Test fun laterPieceFailingReadsTheRestWithTheSystemVoice() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer(); val system = FakeSystem()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, system)
        r.toggle("a", "One. Two. Three.")
        srv.ok("One."); srv.fail("Two. Three.")
        assertEquals(480, player.written); assertEquals(listOf("Two. Three."), system.spoken)
    }

    @Test fun stopWhileTheSystemFallbackSpeaksStopsIt() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val system = FakeSystem()
        val r = ServerReadAloud(backgroundScope, srv::fetch, FakePlayer(), system)
        r.toggle("a", "One."); srv.fail("One.")
        r.stop()
        assertNull(r.playing.value); assertTrue(system.stops >= 1)
    }

    @Test fun nothingToSpeakPlaysNothing() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server()
        val r = ServerReadAloud(backgroundScope, srv::fetch, FakePlayer(), null)
        r.toggle("a", "```code```")
        assertNull(r.playing.value); assertEquals(emptyList(), srv.asked)
    }

    @Test fun releaseStopsAndReleasesThePlayer() = runTest(UnconfinedTestDispatcher()) {
        val srv = Server(); val player = FakePlayer()
        val r = ServerReadAloud(backgroundScope, srv::fetch, player, null)
        r.toggle("a", "Hi."); r.release()
        assertNull(r.playing.value); assertTrue(player.released)
    }
}
