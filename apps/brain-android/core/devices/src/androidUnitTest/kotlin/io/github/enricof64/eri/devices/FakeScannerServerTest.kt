// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import io.ktor.client.engine.okhttp.OkHttp
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import java.net.InetAddress
import java.net.InetSocketAddress
import java.util.concurrent.atomic.AtomicInteger
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * A fake eSCL scanner (invented "Nova Scan 500") and a fake IPP printer on a real local socket, driven through the OkHttp engine the app
 * uses on Android: the same HTTP code path as on a phone, with real headers, a real `Location`, a real 404 at the end of the pages.
 */
class FakeScannerServerTest {
    private val server: HttpServer = HttpServer.create(InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0)
    private val pagesLeft = AtomicInteger(3)
    private val posted = mutableListOf<String>()
    private val deleted = AtomicInteger(0)
    private var ippBody = ByteArray(0)

    private fun reply(x: HttpExchange, code: Int, body: ByteArray = ByteArray(0), type: String? = null, extra: Map<String, String> = emptyMap()) {
        type?.let { x.responseHeaders.add("Content-Type", it) }
        extra.forEach { (k, v) -> x.responseHeaders.add(k, v) }
        x.sendResponseHeaders(code, if (body.isEmpty()) -1 else body.size.toLong())
        if (body.isNotEmpty()) x.responseBody.use { it.write(body) } else x.close()
    }

    init {
        server.createContext("/eSCL") { x ->
            val p = x.requestURI.path
            when {
                x.requestMethod == "GET" && p == "/eSCL/ScannerCapabilities" -> reply(x, 200, Fixtures.CAPS.toByteArray(), "text/xml")
                x.requestMethod == "GET" && p == "/eSCL/ScannerStatus" -> reply(x, 200, Fixtures.status().toByteArray(), "text/xml")
                x.requestMethod == "POST" && p == "/eSCL/ScanJobs" -> {
                    posted.add(x.requestBody.readBytes().decodeToString())
                    reply(x, 201, extra = mapOf("Location" to "http://${x.localAddress.address.hostAddress}:${x.localAddress.port}/eSCL/ScanJobs/9"))
                }
                x.requestMethod == "GET" && p == "/eSCL/ScanJobs/9/NextDocument" ->
                    if (pagesLeft.getAndDecrement() > 0) reply(x, 200, Fixtures.jpeg(2480, 3508, 1000), "image/jpeg") else reply(x, 404)
                x.requestMethod == "DELETE" && p == "/eSCL/ScanJobs/9" -> { deleted.incrementAndGet(); reply(x, 200) }
                else -> reply(x, 404)
            }
        }
        server.createContext("/ipp/print") { x ->
            ippBody = x.requestBody.readBytes()
            // job-id 7, status successful-ok
            reply(x, 200, byteArrayOf(2, 0, 0, 0, 0, 0, 0, 1, 2, 0x21, 0, 6) + "job-id".toByteArray() + byteArrayOf(0, 4, 0, 0, 0, 7, 3), "application/ipp")
        }
        server.start()
    }

    private val dev get() = Fixtures.scanner.copy(host = "127.0.0.1", port = server.address.port)

    @AfterTest fun stop() = server.stop(0)

    @Test fun scansAThreePageFeederJobOverRealHttp() = runBlocking {
        val http = deviceHttpClient(OkHttp.create())
        val c = EsclClient(http, dev, pollMs = 5)
        val caps = c.capabilities()
        assertEquals("Nova Scan 500", caps.makeAndModel); assertTrue(caps.hasDuplex)
        val pages = c.scan(ScanSettings(ScanSource.FEEDER, ScanColor.GRAY, 200, ScanPaper.A4, duplex = true), caps).toList()
        assertEquals(3, pages.size)
        assertEquals(2480, Jpeg.size(pages[0].bytes)?.width)
        assertEquals(1, deleted.get())
        assertTrue("<scan:Duplex>true</scan:Duplex>" in posted.single() && "Grayscale8" in posted.single())
    }

    @Test fun printsAPdfOverRealHttp() = runBlocking {
        val http = deviceHttpClient(OkHttp.create())
        val r = IppClient(http, Fixtures.printer.copy(host = "127.0.0.1", port = server.address.port)).print("%PDF-1.4 invented".toByteArray(), "application/pdf", "Invented")
        assertEquals(7, r.jobId)
        assertTrue(ippBody.decodeToString().endsWith("%PDF-1.4 invented"))
    }

    @Test fun anUnreachableDeviceIsNamed() = runBlocking {
        // a port nobody listens on: bound for a moment to get a free number, then closed
        val port = java.net.ServerSocket(0, 1, InetAddress.getLoopbackAddress()).use { it.localPort }
        val http = deviceHttpClient(OkHttp.create())
        val e = runCatching { EsclClient(http, dev.copy(port = port)).capabilities() }.exceptionOrNull()
        assertTrue(e is DeviceError.Unreachable || e is DeviceError.Timeout, e.toString())
    }
}
