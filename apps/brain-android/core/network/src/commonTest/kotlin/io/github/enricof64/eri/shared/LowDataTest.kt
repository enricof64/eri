// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.AudioLeg
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ReadyAudio
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.lowdata.DataSaver
import io.github.enricof64.eri.shared.net.lowdata.LinkInfo
import io.github.enricof64.eri.shared.net.lowdata.LowDataTransport
import io.github.enricof64.eri.shared.net.lowdata.OpusCodecs
import io.github.enricof64.eri.shared.net.lowdata.OpusDecoder
import io.github.enricof64.eri.shared.net.lowdata.OpusEncoder
import io.github.enricof64.eri.shared.net.lowdata.OpusPackets
import io.github.enricof64.eri.shared.net.lowdata.UplinkGate
import io.github.enricof64.eri.shared.net.lowdata.VoiceProfilePolicy
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class LowDataTest {
    // ── the choice of profile ────────────────────────────────────────────────
    private val wifi = LinkInfo(cellular = false, metered = false, roaming = false)
    private val mobile = LinkInfo(cellular = true, metered = true, roaming = false)

    @Test fun weakLinkIsLowOnAutoOnly() {
        val weakWifi = wifi.copy(weak = true)
        assertEquals("low", VoiceProfilePolicy.choose(DataSaver.AUTO, weakWifi, true))
        assertEquals("standard", VoiceProfilePolicy.choose(DataSaver.OFF, weakWifi, true))
        assertEquals("standard", VoiceProfilePolicy.choose(DataSaver.AUTO, weakWifi, codecsOk = false))
    }

    @Test fun weakDetection() {
        assertTrue(LinkInfo.isWeak(validated = false, downstreamKbps = 50_000))
        assertTrue(LinkInfo.isWeak(validated = true, downstreamKbps = 400))
        assertFalse(LinkInfo.isWeak(validated = true, downstreamKbps = 20_000))
        assertFalse(LinkInfo.isWeak(validated = true, downstreamKbps = 0))
    }

    @Test fun savedChoiceRoundTrips() {
        DataSaver.entries.forEach { assertEquals(it, DataSaver.parse(it.name.lowercase())) }
        assertEquals(DataSaver.AUTO, DataSaver.parse("junk"))
        assertEquals(DataSaver.AUTO, DataSaver.parse(null))
    }

    @Test fun autoIsLowOnMobileMeteredAndRoamingOnly() {
        assertEquals("standard", VoiceProfilePolicy.choose(DataSaver.AUTO, wifi, true))
        assertEquals("low", VoiceProfilePolicy.choose(DataSaver.AUTO, mobile, true))
        assertEquals("low", VoiceProfilePolicy.choose(DataSaver.AUTO, wifi.copy(metered = true), true))
        assertEquals("low", VoiceProfilePolicy.choose(DataSaver.AUTO, wifi.copy(roaming = true), true))
    }

    @Test fun onAndOffOverrideTheLink() {
        assertEquals("low", VoiceProfilePolicy.choose(DataSaver.ON, wifi, true))
        assertEquals("standard", VoiceProfilePolicy.choose(DataSaver.OFF, mobile, true))
    }

    @Test fun neverLowWithoutAWorkingCodec() {
        assertEquals("standard", VoiceProfilePolicy.choose(DataSaver.ON, mobile, codecsOk = false))
        assertEquals(DataSaver.AUTO, DataSaver.parse(null))
        assertEquals(DataSaver.ON, DataSaver.parse("on"))
        assertEquals(DataSaver.AUTO, DataSaver.parse("whatever"))
    }

    // ── packing ──────────────────────────────────────────────────────────────
    private fun frame(toc: Int, n: Int, fill: Int) = ByteArray(n + 1) { if (it == 0) toc.toByte() else fill.toByte() }

    @Test fun threeFramesBecomeOneCode3PacketAndBack() {
        val f = listOf(frame(0x78, 40, 1), frame(0x78, 41, 2), frame(0x78, 300, 3))
        val p = assertNotNull(OpusPackets.pack(f))
        assertEquals(0x7B, p[0].toInt() and 0xFF)            // same config, code 3
        assertEquals(0x80 or 3, p[1].toInt() and 0xFF)       // VBR, 3 frames
        val back = assertNotNull(OpusPackets.unpack(p))
        assertEquals(3, back.size)
        f.zip(back).forEach { (a, b) -> assertContentEquals(a, b) }
    }

    @Test fun differentConfigsAreNotMixed() {
        assertNull(OpusPackets.pack(listOf(frame(0x78, 10, 1), frame(0x68, 10, 1))))
        assertNull(OpusPackets.pack(listOf(frame(0x79, 10, 1), frame(0x79, 10, 1)))) // already multi-frame
        assertNull(OpusPackets.pack(emptyList()))
    }

    @Test fun oneFrameIsLeftAlone() {
        val f = frame(0x78, 20, 7)
        assertContentEquals(f, OpusPackets.pack(listOf(f)))
        assertNull(OpusPackets.unpack(byteArrayOf()))
    }

    // ── DTX ──────────────────────────────────────────────────────────────────
    @Test fun silenceIsDroppedAfterTheHangover() {
        val g = UplinkGate(hangoverChunks = 2)
        val loud = ShortArray(960) { 4000 }
        val quiet = ShortArray(960)
        assertTrue(g.accept(loud))
        assertTrue(g.accept(quiet)); assertTrue(g.accept(quiet))   // the hang-over
        assertFalse(g.accept(quiet)); assertFalse(g.accept(quiet))
        assertTrue(g.accept(loud))                                 // sound again: sent, hang-over renewed
        assertTrue(g.accept(quiet))
        g.reset()
        assertTrue(g.accept(quiet))                                // the start of a turn always passes
    }

    // ── the transport ────────────────────────────────────────────────────────
    private class FakeInner(val server: List<AssistFrame>) : AssistTransport {
        val sentAudio = ArrayList<ByteArray>()
        val sent = ArrayList<ClientMessage>()
        override val incoming: Flow<AssistFrame> = flowOf(*server.toTypedArray())
        override suspend fun send(message: ClientMessage) { sent += message }
        override suspend fun sendAudio(pcm: ByteArray) { sentAudio += pcm }
        override suspend fun close() {}
    }

    /** An «encoder» that makes one 20 ms packet per 320 samples, filled with the call counter; a decoder that doubles the length. */
    private class FakeCodecs(val ok: Boolean = true) : OpusCodecs {
        var encoded = 0
        override fun available() = ok
        override fun encoder() = object : OpusEncoder {
            override fun encode(pcm: ShortArray): List<ByteArray> = List(pcm.size / 320) { encoded++; frame2(0x78, 30, encoded) }
            override fun flush() = emptyList<ByteArray>()
            override fun reset() {}
            override fun release() {}
        }
        override fun decoder() = object : OpusDecoder {
            override fun decode(packet: ByteArray) = ShortArray(packet.size) { 100 }
            override fun drain() = ShortArray(4) { 7 }
            override fun reset() {}
            override fun release() {}
        }
        private fun frame2(toc: Int, n: Int, fill: Int) = ByteArray(n + 1) { if (it == 0) toc.toByte() else fill.toByte() }
    }

    private fun pcm(samples: Int, v: Short = 3000) = ByteArray(samples * 2) { i -> if (i % 2 == 0) v.toByte() else (v.toInt() shr 8).toByte() }

    private fun ready(profile: String, opus: Boolean = true) = AssistFrame.Message(
        ServerMessage.Ready(
            sessionId = "s",
            audio = ReadyAudio(profile, AudioLeg(if (opus) "opus" else "pcm16", 16000), AudioLeg(if (opus) "opus" else "pcm16", 24000)),
        ),
    )

    @Test fun nothingChangesUntilTheServerSaysLow() = runTest {
        val inner = FakeInner(listOf(ready("standard", opus = false)))
        val t = LowDataTransport(inner, FakeCodecs())
        t.incoming.toList()
        assertFalse(t.low)
        t.sendAudio(pcm(512))
        assertEquals(1, inner.sentAudio.size)
        assertEquals(1024, inner.sentAudio[0].size)
    }

    @Test fun anOlderServerWithoutReadyAudioStaysOnPcm() = runTest {
        val inner = FakeInner(listOf(AssistFrame.Message(ServerMessage.Ready(sessionId = "s"))))
        val t = LowDataTransport(inner, FakeCodecs())
        t.incoming.toList()
        assertFalse(t.low)
    }

    @Test fun uplinkSendsOnePackedPacketPerSixtyMilliseconds() = runTest {
        val inner = FakeInner(listOf(ready("low")))
        val t = LowDataTransport(inner, FakeCodecs())
        t.incoming.toList()
        assertTrue(t.low)
        t.send(ClientMessage.AudioStart("t1"))
        repeat(4) { t.sendAudio(pcm(512)) }   // 2048 samples = 2 chunks of 960 + 128 left
        assertEquals(2, inner.sentAudio.size)
        inner.sentAudio.forEach { p -> assertEquals(3, OpusPackets.unpack(p)?.size) }
        t.send(ClientMessage.AudioEnd("t1"))  // the tail (128 samples, padded) is encoded and the packets are sent before audio_end
        assertTrue(inner.sentAudio.size >= 3)
        assertTrue(inner.sent.last() is ClientMessage.AudioEnd)
    }

    @Test fun downlinkPacketsAreDecodedBetweenAudioStartAndEnd() = runTest {
        val inner = FakeInner(
            listOf(
                ready("low"),
                AssistFrame.Message(ServerMessage.AudioStart("t", 24000, codec = "opus", bitrate = 16000, frameMs = 40)),
                AssistFrame.Audio(ByteArray(50)),
                AssistFrame.Message(ServerMessage.AudioEnd("t")),
                AssistFrame.Audio(ByteArray(7)),    // outside a turn: untouched
            ),
        )
        val t = LowDataTransport(inner, FakeCodecs())
        val out = t.incoming.toList()
        val audio = out.filterIsInstance<AssistFrame.Audio>()
        assertEquals(3, audio.size)
        assertEquals(100, audio[0].pcm.size)   // 50 decoded samples as 16-bit
        assertEquals(8, audio[1].pcm.size)     // the decoder's tail comes out before audio_end
        assertTrue(out.indexOf(out.filterIsInstance<AssistFrame.Message>().last { it.message is ServerMessage.AudioEnd }) > out.indexOf(audio[1]))
        assertEquals(7, audio[2].pcm.size)
    }

    @Test fun pcmDownlinkIsLeftAloneEvenInLowProfile() = runTest {
        val inner = FakeInner(listOf(ready("low"), AssistFrame.Message(ServerMessage.AudioStart("t", 24000)), AssistFrame.Audio(ByteArray(12))))
        val t = LowDataTransport(inner, FakeCodecs())
        assertEquals(12, t.incoming.toList().filterIsInstance<AssistFrame.Audio>().single().pcm.size)
    }
}
