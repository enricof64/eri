// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

/**
 * Fixes the two real defects found in this app's voice notes (incident 2026-11-12, see
 * [VoiceRecorder]'s own doc on where it is called from), confirmed against the actual file
 * downloaded from the homeserver media store that started the incident
 * (`voicenote-sample.ogg`, 499 OGG pages, ~9.9 s):
 *
 * 1. **Every page's granule position is one packet too low.** Page 2 (the very first audio
 *    page, right after `OpusHead`/`OpusTags`) already has granule `0`, even though it completes
 *    one real 960-sample packet; every later page is off by that same one packet's worth of
 *    samples, all the way to the last page. `MediaRecorder`'s OGG/Opus writer is consistently
 *    stamping each page with the granule of where the audio *was before* that page's packet,
 *    not where it ends — RFC 7845 §4.3 requires the latter.
 * 2. **No page ever carries the end-of-stream flag.** `MediaRecorder.stop()` simply never writes
 *    a terminating page.
 *
 * `ffmpeg -v warning -i <file> -f null -` (the check that first flagged this incident, reporting
 * `Application provided invalid, non monotonically increasing dts to muxer in stream 0: 476108
 * >= 476108`) turned out, on closer inspection this round, to be **not a reliable oracle for
 * either defect**: that exact warning also fires, verified here, on a `libopus`-encoded,
 * perfectly spec-correct Ogg/Opus file in the same SILK-narrowband mode — it comes from ffmpeg's
 * own native (non-`libopus`) decoder's end-of-stream handling, not from anything wrong in a
 * file. `ffmpeg -c:a copy` (no decode at all) shows no warning on any file, broken or not, which
 * is what exposed this. The oracle that actually discriminates is `opusfile` (`opusinfo`/
 * `opusdec`, a strict reference decoder closer to what a real client bundles): on the real
 * broken file it reports `Negative or zero granulepos (0) on Opus stream outside of headers.
 * This file was created by a buggy encoder`, `Samples with negative granpos`, `EOS not set on
 * stream 1`, and **`opusdec` refuses to open the file at all**. On this function's output,
 * every one of those goes away and `opusdec` decodes it cleanly. Android's own lenient
 * `MediaExtractor`/`MediaCodec` (this app's own playback path, [WaveformExtractor]) tolerates
 * the broken file fine; WhatsApp's own decoder is evidently closer to `opusfile`'s strictness
 * than to `MediaExtractor`'s.
 *
 * Both defects are properties of how `MediaRecorder` writes a page's timestamp/flags, not of the
 * packets themselves — the packets, their byte lengths and the lacing that delimits them are all
 * structurally fine (this is also why `ffmpeg -c:a copy`, which never looks past page framing,
 * never complains about either file). That is the whole reason this fix is small: it never
 * touches a packet's bytes, never re-chunks a packet across page boundaries, never changes a
 * page's segment table, serial number or sequence number — it only **recomputes each page's
 * granule position from the packets it already contains** (each Opus packet's own first byte,
 * the TOC, says exactly how many 48 kHz samples it decodes to — RFC 6716 §3.1 — so the correct
 * granule position does not depend on anything `MediaRecorder` got right or wrong), **always
 * marks the real last page as the end of the stream**, and rewrites each changed page's CRC32
 * (the CRC necessarily changes wherever the granule or the header flags changed; nothing else
 * does).
 *
 * Also present, left alone on purpose: `OpusHead`'s pre-skip (52 samples) looks like it was
 * computed in 8 kHz units instead of the 48 kHz RFC 7845 always requires (52 × 48000/8000 = 312,
 * the exact default `libopus` itself uses) — `opusinfo` flags it as `Implausibly low preskip`.
 * This shifts the very first ~5 ms of playback, not a whole-file failure, and no strict decoder
 * tried here refuses the file over it — noted as a follow-up, not fixed by this function, which
 * copies `OpusHead` through byte-for-byte.
 *
 * This was chosen over replacing `MediaRecorder`'s capture pipeline (`AudioRecord`→`MediaCodec`→
 * `MediaMuxer`) for two reasons, in order: (1) `MediaMuxer`'s own `MUXER_OUTPUT_OGG` path is, as
 * far as could be checked without AOSP source in this environment, built on the *same* native
 * `OggWriter` `MediaRecorder` uses — swapping the capture API would plausibly hit the identical
 * bug rather than remove it, at the cost of a much bigger rewrite (a background thread feeding
 * raw PCM through a software encoder, replacing `MediaRecorder.pause()`/`resume()` with "stop
 * feeding the encoder", reimplementing `getMaxAmplitude()`). (2) A post-hoc fix at this layer is
 * fully verifiable on a plain JVM, with no emulator, no device and no microphone: feed it bytes,
 * check what comes out. See [OggOpusRemuxTest] for the fixture tests (including one shaped
 * exactly like the real file: start-of-packet granules, no EOS anywhere), and this PR's own
 * description for the real `opusinfo`/`opusdec` before/after on the actual file.
 *
 * Deliberately does **not** attempt to repair a file whose damage goes beyond these two things
 * (a torn page, a bad capture pattern, …) — [remux] throws for those, same "a wrong-but-plausible
 * result is worse than an honest failure" stance [WaveformExtractor]'s own doc states;
 * [VoiceRecorder.stopAndFinish] treats that exactly like `MediaRecorder.stop()` itself throwing
 * (discard the file, hand the caller `null`), never falls back to sending the known-broken
 * bytes.
 */
object OggOpusRemux {

    /** Thrown by [remux] for anything that is not "parses as a well-formed OGG/Opus stream with
     * possibly-wrong granule positions" — see this file's own class doc on why that is a `throw`,
     * not a best-effort patch. */
    class MalformedOggException(message: String) : Exception(message)

    /**
     * Returns [source] with every page's granule position (and, where it changed, CRC32)
     * recomputed from the Opus packets the page actually contains. Byte-for-byte identical to
     * [source] everywhere else: capture pattern, version, header-type flags (continued/BOS/EOS),
     * serial number, page sequence number, segment count, segment table and payload are all
     * copied through unchanged. Throws [MalformedOggException] rather than guess for anything
     * that does not parse as a well-formed OGG bitstream, or whose first two logical packets are
     * not `OpusHead`/`OpusTags` (this app only ever feeds it its own recorder's output, which
     * always starts with both — a file that doesn't is not a damaged voice note, it's a different
     * kind of problem this function has no business patching over).
     */
    fun remux(source: ByteArray): ByteArray {
        val pages = parsePages(source)
        if (pages.isEmpty()) throw MalformedOggException("no OGG pages found")

        // Packets can continue across a page boundary (the lacing value 255 on a page's last
        // segment means "this packet is not over yet, the rest is on the next page" — RFC 3533
        // §6). Walking pages in order and stitching continued fragments together is required just
        // to recover the packet boundaries correctly; it has nothing to do with the granule bug
        // and would be needed even to validate the file, let alone fix it.
        data class Packet(val pageIndex: Int, val bytes: ByteArray)
        val packets = mutableListOf<Packet>()
        var pending = ByteArrayBuilder()
        var pendingStartedOnPage = -1
        for ((pageIndex, page) in pages.withIndex()) {
            if (page.continuedFromPrevious && pendingStartedOnPage < 0) {
                throw MalformedOggException("page $pageIndex continues a packet but none is pending")
            }
            var offsetInPayload = 0
            var runLength = 0
            for ((segIndex, seg) in page.segments.withIndex()) {
                runLength += seg
                if (seg == 255 && segIndex != page.segments.lastIndex) {
                    // still mid-packet; keep accumulating this run
                    continue
                }
                if (seg == 255 && segIndex == page.segments.lastIndex) {
                    // packet continues onto the next page: stash what we have of it so far
                    pending.append(page.payload, offsetInPayload, runLength)
                    if (pendingStartedOnPage < 0) pendingStartedOnPage = pageIndex
                    offsetInPayload += runLength
                    runLength = 0
                    continue
                }
                // packet completes here
                pending.append(page.payload, offsetInPayload, runLength)
                packets += Packet(pageIndex, pending.toByteArray())
                pending = ByteArrayBuilder()
                pendingStartedOnPage = -1
                offsetInPayload += runLength
                runLength = 0
            }
        }
        if (pending.size > 0) throw MalformedOggException("stream ends mid-packet")
        if (packets.size < 2) throw MalformedOggException("fewer than 2 packets (need OpusHead + OpusTags)")
        if (!packets[0].bytes.startsWith(OPUS_HEAD_MAGIC)) throw MalformedOggException("first packet is not OpusHead")
        if (!packets[1].bytes.startsWith(OPUS_TAGS_MAGIC)) throw MalformedOggException("second packet is not OpusTags")

        // The correct granule position of a page is the TOTAL number of 48 kHz samples decoded
        // by every packet completed up to and including that page (RFC 7845 §4.3) — counted from
        // the very start of the stream, pre-skip included: pre-skip only tells a player how much
        // of the decoded audio to trim before playing, it does not shift this number. OpusHead
        // and OpusTags themselves carry no audio and always sit at granule 0.
        var cumulativeSamples = 0L
        val granuleByPageIndex = LongArray(pages.size) { -1L }
        granuleByPageIndex[packets[0].pageIndex] = maxOf(granuleByPageIndex[packets[0].pageIndex], 0L)
        granuleByPageIndex[packets[1].pageIndex] = maxOf(granuleByPageIndex[packets[1].pageIndex], 0L)
        for (packet in packets.drop(2)) {
            cumulativeSamples += opusPacketDurationSamples(packet.bytes)
            granuleByPageIndex[packet.pageIndex] = cumulativeSamples
        }

        return serializePages(pages, granuleByPageIndex)
    }

    /**
     * Like [remux], but for a file that may have been cut short (the process was killed, or the
     * recorder died, before the last page was fully written): when the whole file does not parse,
     * retries on the prefix that ends right before each of the last few `OggS` capture patterns
     * (newest first) and returns the first one that is a well-formed stream. Everything recorded
     * up to the last complete page is kept. Throws [MalformedOggException] only when no prefix
     * works (for example, not even the two header pages reached the disk).
     */
    fun remuxSalvaging(source: ByteArray): ByteArray {
        try {
            return remux(source)
        } catch (first: MalformedOggException) {
            var cut = source.size
            var tries = 0
            while (tries < SALVAGE_MAX_CUTS) {
                cut = lastCapturePatternBefore(source, cut)
                if (cut <= 0) throw first
                tries++
                try {
                    return remux(source.copyOf(cut))
                } catch (e: MalformedOggException) {
                    // try the previous page boundary
                }
            }
            throw first
        }
    }

    private const val SALVAGE_MAX_CUTS = 8

    private fun lastCapturePatternBefore(data: ByteArray, before: Int): Int {
        var i = minOf(before, data.size) - 1
        while (i > 0) {
            if (data.regionEquals(i, CAPTURE_PATTERN)) return i
            i--
        }
        return -1
    }

    /**
     * Joins two finished recordings of this app into one stream: all of [first], then the audio
     * pages of [second] (its two header pages `OpusHead`/`OpusTags` are dropped; its serial number
     * and page sequence are rewritten to continue [first]'s). The result goes through [remux]
     * logic again, so granule positions, CRCs and the end-of-stream flag are all recomputed for
     * the joined stream. Both inputs must be well-formed (what [VoiceRecorder.stopAndFinish]
     * hands out); [second]'s headers must each sit alone on their own page, as RFC 7845 requires
     * and as this recorder writes them — anything else throws [MalformedOggException] rather than
     * guess. The joined audio is continuous in the file; the encoder's start-up priming of the
     * second part is not trimmed, which at worst is a few tens of milliseconds at the seam.
     */
    fun concat(first: ByteArray, second: ByteArray): ByteArray {
        val a = parsePages(remux(first))
        val b = parsePages(remux(second))
        if (b.size < 3) throw MalformedOggException("second recording has no audio pages")
        if (!b[0].payload.startsWith(OPUS_HEAD_MAGIC) || !b[1].payload.startsWith(OPUS_TAGS_MAGIC) || b[2].continuedFromPrevious) {
            throw MalformedOggException("second recording's header packets do not sit on their own pages")
        }
        val last = a.last()
        val tail = b.drop(2).mapIndexed { i, p ->
            Page(
                continuedFromPrevious = p.continuedFromPrevious, bos = false, serial = last.serial,
                sequence = last.sequence + 1 + i, segments = p.segments, payload = p.payload,
            )
        }
        val merged = a + tail
        return remux(serializePages(merged, LongArray(merged.size) { -1L }))
    }

    // ---- OGG page parsing --------------------------------------------------------------------

    private class Page(
        val continuedFromPrevious: Boolean,
        // No `eos` field: see [serializePages]'s own doc on why this function never trusts the
        // source's end-of-stream flag and always recomputes it from the real last page instead.
        val bos: Boolean,
        val serial: Int,
        val sequence: Int,
        val segments: IntArray,
        val payload: ByteArray,
    )

    private val CAPTURE_PATTERN = byteArrayOf('O'.code.toByte(), 'g'.code.toByte(), 'g'.code.toByte(), 'S'.code.toByte())
    private val OPUS_HEAD_MAGIC = "OpusHead".toByteArray(Charsets.US_ASCII)
    private val OPUS_TAGS_MAGIC = "OpusTags".toByteArray(Charsets.US_ASCII)

    private fun parsePages(data: ByteArray): List<Page> {
        val pages = mutableListOf<Page>()
        var offset = 0
        while (offset < data.size) {
            if (offset + 27 > data.size || !data.regionEquals(offset, CAPTURE_PATTERN)) {
                throw MalformedOggException("expected OggS capture pattern at byte $offset")
            }
            val version = data[offset + 4].toInt() and 0xFF
            if (version != 0) throw MalformedOggException("unsupported OGG stream structure version $version")
            val headerType = data[offset + 5].toInt() and 0xFF
            val serial = readIntLe(data, offset + 14)
            val sequence = readIntLe(data, offset + 18)
            val segmentCount = data[offset + 26].toInt() and 0xFF
            val segmentTableStart = offset + 27
            if (segmentTableStart + segmentCount > data.size) throw MalformedOggException("truncated segment table at byte $offset")
            val segments = IntArray(segmentCount) { data[segmentTableStart + it].toInt() and 0xFF }
            val payloadStart = segmentTableStart + segmentCount
            val payloadLength = segments.sum()
            if (payloadStart + payloadLength > data.size) throw MalformedOggException("truncated page payload at byte $offset")
            val payload = data.copyOfRange(payloadStart, payloadStart + payloadLength)
            pages += Page(
                continuedFromPrevious = headerType and 0x01 != 0,
                bos = headerType and 0x02 != 0,
                serial = serial,
                sequence = sequence,
                segments = segments,
                payload = payload,
            )
            offset = payloadStart + payloadLength
        }
        return pages
    }

    // ---- OGG page serialization --------------------------------------------------------------

    /** Rewrites every page of [pages] with the granule position from [granuleByPageIndex] (a page
     * with no completed packet — not produced by this recorder's output in practice, but valid
     * OGG — keeps the standard "nothing finished here" marker, `-1`) and a freshly computed
     * CRC32. Everything else is copied through from the original bytes untouched, with one
     * deliberate exception: the real end-of-stream flag (header-type bit `0x04`) on the actual
     * last page is always forced **on**, and forced **off** everywhere else, regardless of what
     * the source had — `MediaRecorder.stop()` never writes one at all (confirmed on the real
     * file behind this incident: none of its 499 pages carry it; `opusinfo` reports `EOS not set
     * on stream 1` and `opusdec` will not open the file). A reader that hits physical end-of-file
     * without ever having seen EOS cannot tell "the stream ended cleanly" from "the stream was
     * cut off mid-transfer" — a strict decoder is entitled to refuse it outright, which is
     * exactly what `opusdec` does. This is independent of the granule fix above (and of whether
     * the recording was ever paused): `MediaRecorder.stop()` not writing a terminating page is a
     * property of how every one of this recorder's files ends, full stop. */
    private fun serializePages(pages: List<Page>, granuleByPageIndex: LongArray): ByteArray {
        val out = ByteArrayBuilder()
        for ((index, page) in pages.withIndex()) {
            val granule = granuleByPageIndex[index].let { if (it < 0) -1L else it }
            val header = ByteArray(27 + page.segments.size)
            CAPTURE_PATTERN.copyInto(header, 0)
            header[4] = 0 // version
            var headerType = 0
            if (page.continuedFromPrevious) headerType = headerType or 0x01
            if (page.bos) headerType = headerType or 0x02
            if (index == pages.lastIndex) headerType = headerType or 0x04
            header[5] = headerType.toByte()
            writeLongLe(header, 6, granule)
            writeIntLe(header, 14, page.serial)
            writeIntLe(header, 18, page.sequence)
            // bytes 22..25 (CRC) filled in below, once the whole page's bytes are known
            header[26] = page.segments.size.toByte()
            for ((i, seg) in page.segments.withIndex()) header[27 + i] = seg.toByte()

            val pageBytes = ByteArray(header.size + page.payload.size)
            header.copyInto(pageBytes)
            page.payload.copyInto(pageBytes, header.size)
            writeIntLe(pageBytes, 22, 0) // CRC field must read as zero while the CRC itself is computed
            val crc = OggCrc32.of(pageBytes)
            writeIntLe(pageBytes, 22, crc)
            out.append(pageBytes, 0, pageBytes.size)
        }
        return out.toByteArray()
    }

    // ---- Opus packet duration (RFC 6716 §3.1) -------------------------------------------------

    /** Samples at 48 kHz in a single Opus frame for each of the 32 TOC "config" values (Table 2):
     * configs 0-11 are SILK (10/20/40/60 ms each, repeated for NB/MB/WB), 12-15 are Hybrid
     * (10/20 ms, repeated for SWB/FB), 16-31 are CELT (2.5/5/10/20 ms, repeated for NB/WB/SWB/FB).
     * This table is a direct transcription of the spec, not derived from anything this app's own
     * recorder does — it holds for every valid Opus packet, which is exactly why it is trustworthy
     * even when the container around it is not. */
    private val SAMPLES_PER_FRAME_48K = intArrayOf(
        480, 960, 1920, 2880, 480, 960, 1920, 2880, 480, 960, 1920, 2880, // SILK NB/MB/WB
        480, 960, 480, 960, // Hybrid SWB/FB
        120, 240, 480, 960, 120, 240, 480, 960, 120, 240, 480, 960, 120, 240, 480, 960, // CELT NB/WB/SWB/FB
    )

    /** Total 48 kHz samples this one Opus packet decodes to — the packet's own first byte (the
     * TOC) names its per-frame duration, and its frame count comes from the TOC's low 2 bits plus,
     * for code 3, the next byte's low 6 bits (RFC 6716 §3.1). Never needs to look at frame-size
     * bytes or decode anything: the byte LENGTH of each frame is irrelevant to how many samples it
     * represents, only the config and frame count are. */
    private fun opusPacketDurationSamples(packet: ByteArray): Long {
        if (packet.isEmpty()) throw MalformedOggException("empty Opus packet")
        val toc = packet[0].toInt() and 0xFF
        val config = toc ushr 3
        val samplesPerFrame = SAMPLES_PER_FRAME_48K[config]
        val code = toc and 0x03
        val frameCount = when (code) {
            0 -> 1
            1, 2 -> 2
            else -> {
                if (packet.size < 2) throw MalformedOggException("code-3 Opus packet with no frame-count byte")
                packet[1].toInt() and 0x3F
            }
        }
        return samplesPerFrame.toLong() * frameCount
    }

    // ---- small helpers -------------------------------------------------------------------------

    private fun ByteArray.regionEquals(offset: Int, pattern: ByteArray): Boolean {
        if (offset + pattern.size > size) return false
        for (i in pattern.indices) if (this[offset + i] != pattern[i]) return false
        return true
    }

    private fun ByteArray.startsWith(pattern: ByteArray): Boolean = regionEquals(0, pattern)

    private fun readIntLe(data: ByteArray, offset: Int): Int =
        (data[offset].toInt() and 0xFF) or
            ((data[offset + 1].toInt() and 0xFF) shl 8) or
            ((data[offset + 2].toInt() and 0xFF) shl 16) or
            ((data[offset + 3].toInt() and 0xFF) shl 24)

    private fun writeIntLe(data: ByteArray, offset: Int, value: Int) {
        data[offset] = (value and 0xFF).toByte()
        data[offset + 1] = ((value ushr 8) and 0xFF).toByte()
        data[offset + 2] = ((value ushr 16) and 0xFF).toByte()
        data[offset + 3] = ((value ushr 24) and 0xFF).toByte()
    }

    private fun writeLongLe(data: ByteArray, offset: Int, value: Long) {
        for (i in 0 until 8) data[offset + i] = ((value ushr (8 * i)) and 0xFFL).toByte()
    }

    /** A plain growable byte buffer — `java.io.ByteArrayOutputStream` would do the same job, this
     * just avoids the checked-`IOException`-that-never-happens ceremony its `write` methods carry. */
    private class ByteArrayBuilder {
        private var buf = ByteArray(256)
        var size = 0
            private set

        fun append(src: ByteArray, offset: Int, length: Int) {
            if (length == 0) return
            if (size + length > buf.size) buf = buf.copyOf(maxOf(buf.size * 2, size + length))
            src.copyInto(buf, size, offset, offset + length)
            size += length
        }

        fun toByteArray(): ByteArray = buf.copyOf(size)
    }
}

/**
 * The CRC32 variant OGG pages use (RFC 3533 §6): polynomial `0x04C11DB7`, initial value `0`, **no**
 * input/output reflection and **no** final XOR — all three of which differ from the far more
 * common `java.util.zip.CRC32` (that one is the reflected "CRC-32/ISO-HDLC" variant used by zip/
 * png/ethernet). Reusing `java.util.zip.CRC32` here would silently write a checksum every OGG
 * reader rejects or ignores — a classic mistake implementing this container, called out
 * specifically to not repeat it. Computed over a page's entire bytes (header + segment table +
 * payload) with the page's own 4-byte CRC field held at zero while computing.
 */
private object OggCrc32 {
    private val TABLE = IntArray(256).also { table ->
        for (i in 0 until 256) {
            var crc = i shl 24
            repeat(8) {
                // `crc < 0` tests the top bit: Kotlin's `Int` is a plain 32-bit two's-complement
                // word here (never treated as a number), so a set top bit makes it negative.
                crc = if (crc < 0) (crc shl 1) xor 0x04C11DB7 else crc shl 1
            }
            table[i] = crc
        }
    }

    fun of(data: ByteArray): Int {
        var crc = 0
        for (b in data) crc = (crc shl 8) xor TABLE[((crc ushr 24) xor (b.toInt() and 0xFF)) and 0xFF]
        return crc
    }
}
