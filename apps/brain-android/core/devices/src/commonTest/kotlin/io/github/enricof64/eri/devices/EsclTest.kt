// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import io.ktor.utils.io.ByteReadChannel
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class EsclTest {
    @Test fun readsCapabilities() {
        val c = EsclXml.parseCapabilities(Fixtures.CAPS)
        assertEquals("Nova Scan 500", c.makeAndModel)
        assertEquals("00000000-0000-4000-8000-0000000000a1", c.uuid)
        assertEquals(listOf(ScanSource.PLATEN, ScanSource.FEEDER), c.sources)
        assertEquals(listOf(150, 300, 600), c.platen!!.dpis)
        assertEquals(listOf(ScanColor.BLACK_WHITE, ScanColor.GRAY, ScanColor.COLOR), c.platen!!.colors)
        assertEquals(listOf(100, 150, 200, 300), c.feeder!!.dpis) // a range becomes the usual steps inside it
        assertTrue(c.hasDuplex)
        assertEquals(3507, c.platen!!.maxHeight)
    }

    @Test fun duplexIsOnlyOfferedWhenAnnounced() {
        val noDuplex = Fixtures.CAPS.substringBefore("<scan:AdfDuplexInputCaps>") + "</scan:Adf></scan:ScannerCapabilities>"
        assertTrue(!EsclXml.parseCapabilities(noDuplex).hasDuplex)
    }

    @Test fun rejectsAnswersThatAreNotCapabilities() {
        assertFailsWith<DeviceError.Protocol> { EsclXml.parseCapabilities("<html><body>login</body></html>") }
        assertFailsWith<DeviceError.Protocol> { EsclXml.parseCapabilities("not xml") }
    }

    @Test fun settingsXmlCarriesTheChoicesAndClampsTheRegion() {
        val caps = EsclXml.parseCapabilities(Fixtures.CAPS).platen
        val x = EsclXml.settingsXml(ScanSettings(ScanSource.PLATEN, ScanColor.GRAY, 150, ScanPaper.A4), caps)
        for (p in listOf("<pwg:InputSource>Platen</pwg:InputSource>", "<scan:ColorMode>Grayscale8</scan:ColorMode>", "<scan:XResolution>150</scan:XResolution>", "<pwg:Width>2480</pwg:Width>", "<pwg:Height>3507</pwg:Height>", "image/jpeg"))
            assertTrue(p in x, p)
        assertTrue("Duplex" !in x)
        val f = EsclXml.settingsXml(ScanSettings(ScanSource.FEEDER, duplex = true), null)
        assertTrue("<scan:Duplex>true</scan:Duplex>" in f && "Feeder" in f)
        // flatbed ignores duplex
        assertTrue("Duplex" !in EsclXml.settingsXml(ScanSettings(ScanSource.PLATEN, duplex = true), null))
        Xml.parse(x) // well formed
    }

    @Test fun statusMapsToPlainErrors() {
        val c = EsclClient(deviceHttpClient(MockEngine { respond("") }), Fixtures.scanner)
        assertTrue(c.mapStatus(EsclXml.parseStatus(Fixtures.status(adf = "ScannerAdfJam"))) is DeviceError.PaperJam)
        assertTrue(c.mapStatus(EsclXml.parseStatus(Fixtures.status(adf = "ScannerAdfEmpty"))) is DeviceError.FeederEmpty)
        assertTrue(c.mapStatus(EsclXml.parseStatus(Fixtures.status(adf = "ScannerAdfDoorOpen"))) is DeviceError.CoverOpen)
        assertTrue(c.mapStatus(EsclXml.parseStatus(Fixtures.status(state = "Processing"))) is DeviceError.Busy)
        assertTrue(c.mapStatus(EsclXml.parseStatus(Fixtures.status(state = "Stopped"))) is DeviceError.Stopped)
        assertEquals(null, c.mapStatus(EsclXml.parseStatus(Fixtures.status())))
    }

    @Test fun jobLocationsKeepOnlyThePathOnTheDevice() {
        val c = EsclClient(deviceHttpClient(MockEngine { respond("") }), Fixtures.scanner)
        assertEquals("eSCL/ScanJobs/7", c.jobPath("http://198.51.100.9/eSCL/ScanJobs/7")) // the host is never followed
        assertEquals("eSCL/ScanJobs/7", c.jobPath("/eSCL/ScanJobs/7"))
        assertEquals("eSCL/ScanJobs/7", c.jobPath("ScanJobs/7"))
        assertFailsWith<DeviceError.Protocol> { c.jobPath("/eSCL/../x") }
    }

    private class Fake(val pages: List<ByteArray>, val firstBusy: Int = 0, val jobStatus: Int = 201) {
        val log = mutableListOf<String>()
        var served = 0; var busy = firstBusy
        fun handler(): suspend MockRequestHandleScope.(HttpRequestData) -> HttpResponseData = { req ->
            val p = req.url.encodedPath
            log.add("${req.method.value} $p")
            when {
                req.method == HttpMethod.Post && p == "/eSCL/ScanJobs" ->
                    if (jobStatus == 201) respond("", HttpStatusCode.Created, headersOf(HttpHeaders.Location, "http://192.0.2.50/eSCL/ScanJobs/5")) else respond("", HttpStatusCode.fromValue(jobStatus))
                req.method == HttpMethod.Get && p == "/eSCL/ScanJobs/5/NextDocument" ->
                    if (busy > 0) { busy--; respond("", HttpStatusCode.ServiceUnavailable) }
                    else if (served < pages.size) respond(ByteReadChannel(pages[served++]), HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "image/jpeg"))
                    else respond("", HttpStatusCode.NotFound)
                req.method == HttpMethod.Delete -> respond("", HttpStatusCode.OK)
                p == "/eSCL/ScannerStatus" -> respond(Fixtures.status(adf = "ScannerAdfJam"), HttpStatusCode.OK)
                else -> respond("", HttpStatusCode.NotFound)
            }
        }
    }

    @Test fun feederScanDeliversEveryPageThenDeletesTheJob() = runTest {
        val f = Fake(listOf(Fixtures.jpeg(10, 20), Fixtures.jpeg(10, 20, 5), Fixtures.jpeg(10, 20, 9)), firstBusy = 2)
        val c = EsclClient(deviceHttpClient(MockEngine(f.handler())), Fixtures.scanner, pollMs = 1)
        val got = c.scan(ScanSettings(ScanSource.FEEDER), null).toList()
        assertEquals(3, got.size); assertEquals("image/jpeg", got[0].mime)
        assertEquals("DELETE /eSCL/ScanJobs/5", f.log.last())
    }

    @Test fun flatbedGivesOnePageEvenIfTheDeviceHasMore() = runTest {
        val f = Fake(listOf(Fixtures.jpeg(1, 1), Fixtures.jpeg(1, 1)))
        val got = EsclClient(deviceHttpClient(MockEngine(f.handler())), Fixtures.scanner, pollMs = 1).scan(ScanSettings(ScanSource.PLATEN), null).toList()
        assertEquals(1, got.size)
        assertEquals("DELETE /eSCL/ScanJobs/5", f.log.last())
    }

    @Test fun emptyFeederAndJamAreNamed() = runTest {
        val f = Fake(emptyList())
        val e = assertFailsWith<DeviceError> { EsclClient(deviceHttpClient(MockEngine(f.handler())), Fixtures.scanner, pollMs = 1).scan(ScanSettings(ScanSource.FEEDER), null).toList() }
        assertTrue(e is DeviceError.PaperJam) // the fake status says jam
        assertEquals("DELETE /eSCL/ScanJobs/5", f.log.last())
    }

    @Test fun aRefusedJobStartIsExplainedFromTheStatusOrTheCode() = runTest {
        val busy = Fake(emptyList(), jobStatus = 503)
        assertTrue(assertFailsWith<DeviceError> { EsclClient(deviceHttpClient(MockEngine(busy.handler())), Fixtures.scanner).scan(ScanSettings(), null).toList() } is DeviceError.PaperJam)
        val refused = Fake(emptyList(), jobStatus = 415)
        assertTrue(assertFailsWith<DeviceError> { EsclClient(deviceHttpClient(MockEngine(refused.handler())), Fixtures.scanner).scan(ScanSettings(), null).toList() } is DeviceError.NotSupported)
    }

    @Test fun aScannerThatNeverFinishesTimesOutAndStillCleansUp() = runTest {
        val f = Fake(listOf(Fixtures.jpeg(1, 1)), firstBusy = 1_000_000)
        val c = EsclClient(deviceHttpClient(MockEngine(f.handler())), Fixtures.scanner, pollMs = 10, maxWaitMs = 100)
        assertFailsWith<DeviceError.Timeout> { c.scan(ScanSettings(), null).toList() }
        assertEquals("DELETE /eSCL/ScanJobs/5", f.log.last())
    }

    @Test fun passwordAndUnreachableAreNamed() = runTest {
        val auth = EsclClient(deviceHttpClient(MockEngine { respond("", HttpStatusCode.Unauthorized) }), Fixtures.scanner)
        assertFailsWith<DeviceError.NeedsPassword> { auth.capabilities() }
        val down = EsclClient(deviceHttpClient(MockEngine { throw RuntimeException("connection refused") }), Fixtures.scanner)
        assertFailsWith<DeviceError.Unreachable> { down.capabilities() }
    }
}
