// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.OggOpusRemux
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/**
 * [OggOpusRemux] (incident 2026-11-12: voice notes play back fine inside this app but WhatsApp
 * refuses them with "Questo audio non è disponibile a causa di un problema del file" — root
 * cause confirmed against the real delivered note, see [OggOpusRemux]'s own class doc for the
 * two actual defects and for the `opusinfo`/`opusdec` oracle that caught them; `ffmpeg -v
 * warning -f null` warns about the same file but, verified this round, is not a reliable
 * signal — it fires on perfectly valid Ogg/Opus too) is pure Kotlin on purpose (see its own
 * class doc) precisely so this bug is reproducible and provably fixed on a plain JVM, with no
 * emulator, no device and no microphone — these fixtures are hand-built byte-for-byte rather
 * than real microphone recordings for the same reason this repo's privacy-guard rule gives:
 * never commit the owner's real voice note.
 *
 * The real end-to-end proof (`opusinfo`/`opusdec` before/after on the actual delivered file) is
 * run separately against this host's `jellyfin` container and a throwaway `opus-tools` container
 * — see this PR's own description. These tests cover the logic a one-line tool report can't:
 * exactly which page got which granule, that payload bytes are never touched, and that malformed
 * input is rejected rather than guessed at.
 */
class OggOpusRemuxTest {

    // ---- fixture construction: a tiny, independent OGG page writer -------------------------
    // Deliberately does NOT reuse anything from OggOpusRemux itself (that would make a test
    // "the function agrees with itself"): plain byte layout per RFC 3533 §6, with a garbage
    // granule/CRC in every fixture page — remux() must never trust either, so a fixture that
    // never bothers to compute a real one is itself a small assertion of that.

    private fun lacingFor(payloadLength: Int): IntArray {
        val segs = mutableListOf<Int>()
        var remaining = payloadLength
        while (remaining >= 255) { segs += 255; remaining -= 255 }
        segs += remaining
        return segs.toIntArray()
    }

    private fun page(
        continued: Boolean = false,
        bos: Boolean = false,
        eos: Boolean = false,
        serial: Int = 0x1234,
        sequence: Int,
        segments: IntArray,
        payload: ByteArray,
    ): ByteArray {
        var headerType = 0
        if (continued) headerType = headerType or 0x01
        if (bos) headerType = headerType or 0x02
        if (eos) headerType = headerType or 0x04
        val out = java.io.ByteArrayOutputStream()
        out.write(byteArrayOf('O'.code.toByte(), 'g'.code.toByte(), 'g'.code.toByte(), 'S'.code.toByte()))
        out.write(0) // version
        out.write(headerType)
        // garbage granule position (8 bytes) — a real bug would put a plausible-but-wrong value
        // here; 0xDEADBEEF repeated makes it obvious in a hex dump this was never a real decode.
        out.write(byteArrayOf(0xEF.toByte(), 0xBE.toByte(), 0xAD.toByte(), 0xDE.toByte(), 0xEF.toByte(), 0xBE.toByte(), 0xAD.toByte(), 0xDE.toByte()))
        repeat(4) { out.write((serial ushr (8 * it)) and 0xFF) }
        repeat(4) { out.write((sequence ushr (8 * it)) and 0xFF) }
        out.write(byteArrayOf(0, 0, 0, 0)) // garbage CRC — remux() must recompute, never trust this
        out.write(segments.size)
        segments.forEach { out.write(it) }
        out.write(payload)
        return out.toByteArray()
    }

    /** `toc` for a plain code-0 (single frame) packet of the given config. */
    private fun opusPacket(config: Int, extraBytes: Int = 0): ByteArray =
        byteArrayOf((config shl 3).toByte()) + ByteArray(extraBytes)

    /** `toc` for a code-3 packet (frame count given explicitly, no VBR/padding bits set). */
    private fun opusPacketCode3(config: Int, frameCount: Int, extraBytes: Int = 0): ByteArray =
        byteArrayOf(((config shl 3) or 0x03).toByte(), frameCount.toByte()) + ByteArray(extraBytes)

    private val OPUS_HEAD = "OpusHead".toByteArray(Charsets.US_ASCII) + ByteArray(11) // minimal plausible length
    private val OPUS_TAGS = "OpusTags".toByteArray(Charsets.US_ASCII) + ByteArray(8)

    // ---- a tiny, independent OGG page reader for assertions on the remuxed output ----------

    private class ReadPage(val granule: Long, val serial: Int, val sequence: Int, val bos: Boolean, val eos: Boolean, val payload: ByteArray)

    private fun readPages(data: ByteArray): List<ReadPage> {
        val pages = mutableListOf<ReadPage>()
        var offset = 0
        fun u32(o: Int) = (data[o].toInt() and 0xFF) or ((data[o + 1].toInt() and 0xFF) shl 8) or
            ((data[o + 2].toInt() and 0xFF) shl 16) or ((data[o + 3].toInt() and 0xFF) shl 24)
        while (offset < data.size) {
            assertEquals("OggS", String(data, offset, 4, Charsets.US_ASCII))
            val headerType = data[offset + 5].toInt() and 0xFF
            var granule = 0L
            for (i in 0 until 8) granule = granule or ((data[offset + 6 + i].toLong() and 0xFF) shl (8 * i))
            val serial = u32(offset + 14)
            val sequence = u32(offset + 18)
            val segCount = data[offset + 26].toInt() and 0xFF
            val segStart = offset + 27
            val segments = IntArray(segCount) { data[segStart + it].toInt() and 0xFF }
            val payloadStart = segStart + segCount
            val payloadLength = segments.sum()
            val payload = data.copyOfRange(payloadStart, payloadStart + payloadLength)
            pages += ReadPage(granule, serial, sequence, headerType and 0x02 != 0, headerType and 0x04 != 0, payload)
            offset = payloadStart + payloadLength
        }
        return pages
    }

    /** Independent re-implementation of RFC 3533's OGG CRC32 (poly 0x04C11DB7, no reflection, no
     * final XOR) — checked against [OggOpusRemux]'s own, not copied from it: two clean-room
     * readings of the same published spec should agree, and if they didn't that would itself be
     * the bug to chase down. */
    private fun oggCrc(data: ByteArray, crcFieldOffset: Int): Int {
        val table = IntArray(256)
        for (i in 0 until 256) {
            var crc = i shl 24
            repeat(8) { crc = if (crc < 0) (crc shl 1) xor 0x04C11DB7 else crc shl 1 }
            table[i] = crc
        }
        val zeroed = data.copyOf()
        for (i in 0 until 4) zeroed[crcFieldOffset + i] = 0
        var crc = 0
        for (b in zeroed) crc = (crc shl 8) xor table[((crc ushr 24) xor (b.toInt() and 0xFF)) and 0xFF]
        return crc
    }

    // ---- tests --------------------------------------------------------------------------------

    @Test fun headerPacketsAlwaysLandAtGranuleZero() {
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        val audio = opusPacket(config = 0) // 480 samples
        val a1 = page(sequence = 2, segments = lacingFor(audio.size), payload = audio)
        val out = readPages(OggOpusRemux.remux(head + tags + a1))
        assertEquals(0L, out[0].granule)
        assertEquals(0L, out[1].granule)
        assertEquals(480L, out[2].granule)
    }

    @Test fun granulesAreCumulativeAcrossPages() {
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        val p1 = opusPacket(config = 0) // 480
        val p2 = opusPacket(config = 1) // 960
        val p3 = opusPacket(config = 3) // 2880
        val a1 = page(sequence = 2, segments = lacingFor(p1.size), payload = p1)
        val a2 = page(sequence = 3, segments = lacingFor(p2.size), payload = p2)
        val a3 = page(eos = true, sequence = 4, segments = lacingFor(p3.size), payload = p3)
        val out = readPages(OggOpusRemux.remux(head + tags + a1 + a2 + a3))
        assertEquals(480L, out[2].granule)
        assertEquals(1440L, out[3].granule) // 480 + 960
        assertEquals(4320L, out[4].granule) // + 2880
        assertTrue(out[4].eos)
    }

    @Test fun collidingGranulesOnAnyTwoPagesAreMadeStrictlyIncreasing() {
        // What this PR first suspected the real incident was (a pause/resume boundary where the
        // broken muxer gave two consecutive pages the identical granule position — ffmpeg's own
        // `476108 >= 476108` wording for "not increasing"). The actual root cause, found by
        // checking this function against the real delivered file (see [missingEndOfStreamFlag...]
        // below), turned out to be something else entirely — but a granule collision of this
        // shape is still exactly the class of defect [OggOpusRemux] exists to fix, and every
        // recording this app produces now goes through it regardless of which defect it was.
        // Every fixture's garbage granule in [page] is identical by construction, so this is also
        // just a plain "two arbitrary pages" case, not something specific to pausing.
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        val p1 = opusPacket(config = 1) // 960 samples
        val p2 = opusPacket(config = 1) // 960 samples
        val pA = page(sequence = 2, segments = lacingFor(p1.size), payload = p1)
        val pB = page(sequence = 3, segments = lacingFor(p2.size), payload = p2)
        val out = readPages(OggOpusRemux.remux(head + tags + pA + pB))
        assertTrue(out[2].granule < out[3].granule, "two pages must never come out with colliding granules")
        assertEquals(960L, out[2].granule)
        assertEquals(1920L, out[3].granule)
    }

    @Test fun missingEndOfStreamFlagOnTheRealLastPageIsAlwaysAddedBack() {
        // Half of the actual root cause (see [OggOpusRemux]'s own class doc): none of the real
        // file's 499 pages carried the end-of-stream flag at all — `MediaRecorder.stop()` simply
        // never writes a terminating page. `opusinfo` flags this directly (`EOS not set on
        // stream 1`) and `opusdec` will not open a file in that state. Unrelated to pausing: a
        // plain, never-paused recording ends the exact same way, so it needs the exact same fix
        // — which is why [serializePages] always forces EOS onto the true last page by position,
        // never by trusting the source's own flag.
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        val p1 = opusPacket(config = 1)
        val p2 = opusPacket(config = 1)
        val p3 = opusPacket(config = 1)
        // None of these input pages sets the EOS bit — exactly like the real broken file.
        val a1 = page(sequence = 2, segments = lacingFor(p1.size), payload = p1)
        val a2 = page(sequence = 3, segments = lacingFor(p2.size), payload = p2)
        val a3 = page(sequence = 4, segments = lacingFor(p3.size), payload = p3)
        val out = readPages(OggOpusRemux.remux(head + tags + a1 + a2 + a3))
        assertTrue(out.last().eos, "the real last page must always end up with EOS set")
        out.dropLast(1).forEach { assertTrue(!it.eos, "no page other than the real last one may carry EOS") }
    }

    @Test fun matchesTheRealBrokenFileShape_startOfPacketGranulesAndNoEos() {
        // The OTHER half of the actual root cause, and the one that matters most: the real file
        // did not have "correct, monotonically increasing" granules at all — every page was
        // stamped with the granule of where the audio stood BEFORE that page's own packet, not
        // after (RFC 7845 §4.3 requires the latter). Page 2 (first audio page) had granule 0
        // despite completing a real 960-sample packet; this is exactly what `opusinfo` calls out
        // as `Negative or zero granulepos (0) on Opus stream outside of headers — this file was
        // created by a buggy encoder`. Combined with no EOS anywhere, `opusdec` refuses to open
        // the real file outright. This fixture reproduces both at once, in the real file's own
        // shape (one 960-sample packet per page, lagged-by-one-packet input granules, no EOS).
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        val packets = List(4) { opusPacket(config = 1) } // 960 samples each
        // Input granules: 0, 960, 1920, 2880 — each one packet BEHIND where it truly should be
        // (960, 1920, 2880, 3840). No page sets EOS, including the real last one.
        val laggedGranules = longArrayOf(0, 960, 1920, 2880)
        var sequence = 2
        val audioPages = packets.map { pkt -> page(sequence = sequence++, segments = lacingFor(pkt.size), payload = pkt) }
        // `page()` always writes the same fixed garbage granule, which is enough for every other
        // test; this one specifically needs the real file's own per-page (wrong) values, so
        // patch bytes 6..13 of each page directly to prove remux() ignores them regardless.
        var input = head + tags
        audioPages.forEachIndexed { i, pageBytes ->
            val patched = pageBytes.copyOf()
            for (b in 0 until 8) patched[6 + b] = ((laggedGranules[i] ushr (8 * b)) and 0xFF).toByte()
            input += patched
        }
        val out = readPages(OggOpusRemux.remux(input))
        assertEquals(listOf(960L, 1920L, 2880L, 3840L), out.drop(2).map { it.granule })
        assertTrue(out.last().eos)
        out.dropLast(1).forEach { assertTrue(!it.eos) }
    }

    @Test fun code3FrameCountByteDrivesDuration() {
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        // config 16 = CELT NB, 2.5 ms/frame = 120 samples; 4 frames in one packet.
        val packet = opusPacketCode3(config = 16, frameCount = 4, extraBytes = 10)
        val a1 = page(sequence = 2, segments = lacingFor(packet.size), payload = packet)
        val out = readPages(OggOpusRemux.remux(head + tags + a1))
        assertEquals(480L, out[2].granule) // 4 * 120
    }

    @Test fun packetSpanningTwoPagesIsStitchedAndGranuleLandsOnlyOnTheCompletingPage() {
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        // One 300-byte packet (config 0 -> 480 samples), split 255/45 across two pages — the
        // first page's only segment is a page-terminal 255 (continues), the second page's header
        // declares `continued` and finishes with a 45-byte segment.
        val packet = opusPacket(config = 0, extraBytes = 299)
        val firstChunk = packet.copyOfRange(0, 255)
        val secondChunk = packet.copyOfRange(255, 300)
        val pA = page(sequence = 2, segments = intArrayOf(255), payload = firstChunk)
        val pB = page(continued = true, sequence = 3, segments = intArrayOf(45), payload = secondChunk)
        val out = readPages(OggOpusRemux.remux(head + tags + pA + pB))
        // Page A completed nothing of its own: the standard "nothing finished here" marker.
        assertEquals(-1L, out[2].granule)
        assertEquals(480L, out[3].granule)
        // Payload bytes themselves must be byte-for-byte untouched by the fix.
        assertTrue(firstChunk.contentEquals(out[2].payload))
        assertTrue(secondChunk.contentEquals(out[3].payload))
    }

    @Test fun outputPagesCarryAValidCrcAndUnchangedSerialAndSequence() {
        val head = page(bos = true, serial = 0xABCD, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(serial = 0xABCD, sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        val audio = opusPacket(config = 0)
        val a1 = page(serial = 0xABCD, eos = true, sequence = 2, segments = lacingFor(audio.size), payload = audio)
        val remuxed = OggOpusRemux.remux(head + tags + a1)
        val out = readPages(remuxed)
        out.forEach { assertEquals(0xABCD, it.serial) }
        assertEquals(listOf(0, 1, 2), run {
            var offset = 0
            val seqs = mutableListOf<Int>()
            while (offset < remuxed.size) {
                val segCount = remuxed[offset + 26].toInt() and 0xFF
                var seq = 0
                for (i in 0 until 4) seq = seq or ((remuxed[offset + 18 + i].toInt() and 0xFF) shl (8 * i))
                seqs += seq
                val segStart = offset + 27
                val payloadLen = (0 until segCount).sumOf { remuxed[segStart + it].toInt() and 0xFF }
                offset = segStart + segCount + payloadLen
            }
            seqs
        })
        // Re-verify every page's CRC independently (not by calling back into OggOpusRemux).
        var offset = 0
        while (offset < remuxed.size) {
            val segCount = remuxed[offset + 26].toInt() and 0xFF
            val payloadLen = (0 until segCount).sumOf { remuxed[offset + 27 + it].toInt() and 0xFF }
            val pageLen = 27 + segCount + payloadLen
            val pageBytes = remuxed.copyOfRange(offset, offset + pageLen)
            var storedCrc = 0
            for (i in 0 until 4) storedCrc = storedCrc or ((pageBytes[22 + i].toInt() and 0xFF) shl (8 * i))
            assertEquals(oggCrc(pageBytes, 22), storedCrc)
            offset += pageLen
        }
    }

    @Test fun rejectsAStreamThatDoesNotStartWithOpusHead() {
        val notOpus = page(bos = true, sequence = 0, segments = lacingFor(4), payload = byteArrayOf(1, 2, 3, 4))
        assertFailsWith<OggOpusRemux.MalformedOggException> { OggOpusRemux.remux(notOpus) }
    }

    @Test fun rejectsABadCapturePattern() {
        assertFailsWith<OggOpusRemux.MalformedOggException> { OggOpusRemux.remux(ByteArray(40)) }
    }

    @Test fun rejectsAStreamThatEndsMidPacket() {
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        val tags = page(sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)
        // A page whose last segment is 255 promises more of this packet on a next page that
        // never comes — a torn file, not a "wrong timestamp" file.
        val torn = page(sequence = 2, segments = intArrayOf(255), payload = ByteArray(255))
        assertFailsWith<OggOpusRemux.MalformedOggException> { OggOpusRemux.remux(head + tags + torn) }
    }

    @Test fun rejectsFewerThanTwoPackets() {
        val head = page(bos = true, eos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        assertFailsWith<OggOpusRemux.MalformedOggException> { OggOpusRemux.remux(head) }
    }

    // ---- SPEC 496: salvage of a cut-short file and joining two recordings ---------------------

    private fun headPages(serial: Int): ByteArray =
        page(bos = true, serial = serial, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD) +
            page(serial = serial, sequence = 1, segments = lacingFor(OPUS_TAGS.size), payload = OPUS_TAGS)

    private fun audioPage(serial: Int, sequence: Int, config: Int): ByteArray {
        val p = opusPacket(config)
        return page(serial = serial, sequence = sequence, segments = lacingFor(p.size), payload = p)
    }

    @Test fun salvageKeepsEverythingUpToTheLastCompletePage() {
        val whole = headPages(0x1234) + audioPage(0x1234, 2, 0) + audioPage(0x1234, 3, 1)
        val torn = whole.copyOf(whole.size - 1) // the last page lost its final byte
        assertFailsWith<OggOpusRemux.MalformedOggException> { OggOpusRemux.remux(torn) }
        val out = readPages(OggOpusRemux.remuxSalvaging(torn))
        assertEquals(3, out.size)
        assertEquals(480L, out[2].granule)
        assertTrue(out[2].eos)
    }

    @Test fun salvageOfAnIntactFileEqualsRemux() {
        val whole = headPages(0x1234) + audioPage(0x1234, 2, 0)
        assertTrue(OggOpusRemux.remux(whole).contentEquals(OggOpusRemux.remuxSalvaging(whole)))
    }

    @Test fun salvageFailsWhenEvenTheHeadersAreMissing() {
        val head = page(bos = true, sequence = 0, segments = lacingFor(OPUS_HEAD.size), payload = OPUS_HEAD)
        assertFailsWith<OggOpusRemux.MalformedOggException> { OggOpusRemux.remuxSalvaging(head.copyOf(head.size - 3)) }
    }

    @Test fun concatContinuesSerialSequenceAndGranules() {
        val first = headPages(0x1234) + audioPage(0x1234, 2, 0) + audioPage(0x1234, 3, 1) // 480 + 960
        val second = headPages(0x9999) + audioPage(0x9999, 2, 3) // 2880
        val out = readPages(OggOpusRemux.concat(first, second))
        assertEquals(5, out.size)
        assertEquals(listOf(0, 1, 2, 3, 4), out.map { it.sequence })
        assertTrue(out.all { it.serial == 0x1234 })
        assertEquals(listOf(0L, 0L, 480L, 1440L, 4320L), out.map { it.granule })
        assertEquals(listOf(true, false, false, false, false), out.map { it.bos })
        assertEquals(listOf(false, false, false, false, true), out.map { it.eos })
    }

    @Test fun concatRejectsASecondRecordingWithNoAudio() {
        val first = headPages(0x1234) + audioPage(0x1234, 2, 0)
        assertFailsWith<OggOpusRemux.MalformedOggException> { OggOpusRemux.concat(first, headPages(0x9999)) }
    }
}
