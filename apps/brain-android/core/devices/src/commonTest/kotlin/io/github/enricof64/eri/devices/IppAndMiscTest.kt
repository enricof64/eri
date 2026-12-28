// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.OutgoingContent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class IppAndMiscTest {
    /** A Get-Printer-Attributes answer built by hand (RFC 8010 layout) for the invented "Luna Jet 20". */
    private fun answer(status: Int = 0, state: Int = 3, reasons: List<String> = listOf("none"), formats: List<String> = listOf("application/pdf", "image/jpeg", "image/urf")): ByteArray {
        val o = mutableListOf<Byte>()
        fun u8(v: Int) { o.add(v.toByte()) }
        fun u16(v: Int) { u8(v shr 8); u8(v) }
        fun attr(tag: Int, name: String, v: ByteArray) { u8(tag); u16(name.length); name.encodeToByteArray().forEach { o.add(it) }; u16(v.size); v.forEach { o.add(it) } }
        u16(0x0200); u16(status); u16(0); u16(1)
        u8(1); attr(0x47, "attributes-charset", "utf-8".encodeToByteArray()); attr(0x48, "attributes-natural-language", "en".encodeToByteArray())
        u8(4)
        attr(0x42, "printer-name", "Luna Jet 20".encodeToByteArray())
        attr(0x23, "printer-state", byteArrayOf(0, 0, 0, state.toByte()))
        reasons.forEachIndexed { i, r -> attr(0x44, if (i == 0) "printer-state-reasons" else "", r.encodeToByteArray()) }
        formats.forEachIndexed { i, f -> attr(0x49, if (i == 0) "document-format-supported" else "", f.encodeToByteArray()) }
        attr(0x44, "sides-supported", "one-sided".encodeToByteArray()); attr(0x44, "", "two-sided-long-edge".encodeToByteArray())
        // a collection the reader must skip without choking
        attr(0x34, "media-col-default", ByteArray(0)); attr(0x4A, "", "media-size".encodeToByteArray()); attr(0x21, "", byteArrayOf(0, 0, 0, 5)); attr(0x37, "", ByteArray(0))
        attr(0x22, "color-supported", byteArrayOf(1))
        u8(3)
        return o.toByteArray()
    }

    @Test fun parsesAPrinterAnswerWithMultiValuesAndCollections() {
        val r = IppCodec.parse(answer())
        assertTrue(r.ok)
        assertEquals(listOf("application/pdf", "image/jpeg", "image/urf"), r.values("document-format-supported"))
        assertEquals(listOf("one-sided", "two-sided-long-edge"), r.values("sides-supported"))
        assertEquals(listOf("true"), r.values("color-supported"))
        assertEquals(emptyList(), r.values("media-size")) // inside the collection: dropped
    }

    @Test fun rejectsTruncatedAnswers() {
        val a = answer()
        assertFailsWith<DeviceError.Protocol> { IppCodec.parse(a.copyOf(30)) }
        assertFailsWith<DeviceError.Protocol> { IppCodec.parse(ByteArray(3)) }
    }

    @Test fun printerInfoReadsStateAndFormats() = runTest {
        val seen = mutableListOf<ByteArray>()
        val c = IppClient(deviceHttpClient(MockEngine { req ->
            seen.add((req.body as OutgoingContent.ByteArrayContent).bytes())
            respond(answer(), HttpStatusCode.OK)
        }), Fixtures.printer)
        val i = c.info()
        assertEquals("Luna Jet 20", i.name); assertEquals("idle", i.state)
        assertTrue(i.acceptsPdf && i.acceptsJpeg && i.duplex); assertNull(i.problem())
        // the request: version 2.0, operation 0x000B, and requested-attributes with six values (five of them with an empty name)
        val b = seen.single()
        assertEquals(0x0200, ((b[0].toInt() and 255) shl 8) or (b[1].toInt() and 255))
        assertEquals(0x000B, ((b[2].toInt() and 255) shl 8) or (b[3].toInt() and 255))
        val back = IppCodec.parse(b.copyOf(b.size).also { it[2] = 0; it[3] = 0 })
        assertEquals(6, back.values("requested-attributes").size)
        assertEquals("ipp://192.0.2.60:631/ipp/print", back.values("printer-uri").single())
    }

    @Test fun jamAndPaperProblemsAreNamed() = runTest {
        fun info(reasons: List<String>, state: Int = 3) = IppClient(deviceHttpClient(MockEngine { respond(answer(state = state, reasons = reasons), HttpStatusCode.OK) }), Fixtures.printer)
        assertTrue(info(listOf("media-jam-error")).info().problem() is DeviceError.PaperJam)
        assertTrue(info(listOf("media-empty-warning")).info().problem() is DeviceError.OutOfPaper)
        assertTrue(info(listOf("none"), state = 5).info().problem() is DeviceError.Stopped)
    }

    @Test fun printJobSendsTheDocumentAfterTheAttributesAndReadsTheJobId() = runTest {
        var sent = ByteArray(0)
        val reply = byteArrayOf(2, 0, 0, 0, 0, 0, 0, 2, 1, 0x47, 0, 18) + "attributes-charset".encodeToByteArray() + byteArrayOf(0, 5) + "utf-8".encodeToByteArray() + byteArrayOf(2, 0x21, 0, 6) + "job-id".encodeToByteArray() + byteArrayOf(0, 4, 0, 0, 0, 42, 3)
        val c = IppClient(deviceHttpClient(MockEngine { req -> sent = (req.body as OutgoingContent.ByteArrayContent).bytes(); respond(reply, HttpStatusCode.OK) }), Fixtures.printer)
        val doc = "%PDF-1.4 invented".encodeToByteArray()
        val r = c.print(doc, "application/pdf", "Invented letter", PrintOptions(copies = 2, duplex = true, color = false))
        assertEquals(42, r.jobId)
        assertContentEquals(doc, sent.copyOfRange(sent.size - doc.size, sent.size))
        val head = IppCodec.parse(sent.copyOf(sent.size - doc.size))
        assertEquals(listOf("application/pdf"), head.values("document-format"))
        assertEquals(listOf("2"), head.values("copies")); assertEquals(listOf("two-sided-long-edge"), head.values("sides")); assertEquals(listOf("monochrome"), head.values("print-color-mode"))
    }

    @Test fun busyPrinterStatusIsNamed() = runTest {
        val busy = byteArrayOf(2, 0, 5, 7, 0, 0, 0, 1, 1, 3)
        val c = IppClient(deviceHttpClient(MockEngine { respond(busy, HttpStatusCode.OK) }), Fixtures.printer)
        assertFailsWith<DeviceError.Busy> { c.print(ByteArray(1), "application/pdf", "x") }
    }

    @Test fun jpegSizeIsReadFromTheHeader() {
        val s = Jpeg.size(Fixtures.jpeg(2480, 3508, 40))
        assertEquals(2480, s?.width); assertEquals(3508, s?.height)
        assertNull(Jpeg.size(ByteArray(10))); assertNull(Jpeg.size("%PDF".encodeToByteArray())); assertNull(Jpeg.size(Fixtures.jpeg(5, 5).copyOf(8)))
    }

    @Test fun discoveryTurnsAnnouncementsIntoDevices() {
        val scan = Discovery.toDevice(DiscoveredService("_uscan._tcp.", "Nova Scan 500", "192.0.2.50", 80, mapOf("RS" to "eSCL", "ty" to "Nova Scan 500", "UUID" to "AbC-1")))!!
        assertEquals(DeviceKind.SCANNER, scan.kind); assertEquals("eSCL", scan.root); assertTrue(!scan.tls); assertEquals("AbC-1", scan.uuid)
        val p = Discovery.toDevice(DiscoveredService("_ipps._tcp", "Luna Jet 20", "192.0.2.60", 631, mapOf("rp" to "ipp/print", "pdl" to "application/pdf, image/jpeg", "duplex" to "T")))!!
        assertTrue(p.tls && p.duplex); assertEquals(listOf("application/pdf", "image/jpeg"), p.formats)
        assertNull(Discovery.toDevice(DiscoveredService("_uscan._tcp", "x", "203.0.113.9", 80))) // not on the LAN
        assertNull(Discovery.toDevice(DiscoveredService("_http._tcp", "x", "192.0.2.5", 80)))
        assertNull(Discovery.toDevice(DiscoveredService("_uscan._tcp", "x", "192.0.2.5", 0)))
        assertEquals("eSCL", Discovery.toDevice(DiscoveredService("_uscan._tcp", "x", "192.0.2.5", 80, mapOf("rs" to "../etc")))!!.root)
    }

    @Test fun theSameDeviceFoundTwiceIsKeptOnceAndHttpsWins() {
        val a = Discovery.toDevice(DiscoveredService("_uscan._tcp", "Nova", "192.0.2.50", 80, mapOf("uuid" to "u1")))!!
        val b = Discovery.toDevice(DiscoveredService("_uscans._tcp", "Nova", "192.0.2.50", 443, mapOf("uuid" to "u1")))!!
        val m = Discovery.merge(listOf(a, b))
        assertEquals(1, m.size); assertTrue(m[0].tls)
    }

    @Test fun addByAddressSplitsTheInput() {
        val p = DeviceProbe(deviceHttpClient(MockEngine { respond("") }))
        assertEquals("192.0.2.9" to null, p.split("192.0.2.9"))
        assertEquals("192.0.2.9" to 8080, p.split("http://192.0.2.9:8080/eSCL"))
        assertEquals("fe80::1" to 631, p.split("[fe80::1]:631"))
        assertEquals("nova.local" to null, p.split(" nova.local "))
    }

    @Test fun probeFindsAScannerAndRefusesTheInternet() = runTest {
        val http = deviceHttpClient(MockEngine { req -> if (req.url.encodedPath.endsWith("ScannerCapabilities")) respond(Fixtures.CAPS, HttpStatusCode.OK) else respond("", HttpStatusCode.NotFound) })
        val found = DeviceProbe(http).probe("192.0.2.50")
        assertEquals(1, found.size); assertEquals("Nova Scan 500", found[0].name); assertNotNull(found[0].uuid)
        assertFailsWith<DeviceError.NotLan> { DeviceProbe(http).probe("203.0.113.9") }
    }
}
