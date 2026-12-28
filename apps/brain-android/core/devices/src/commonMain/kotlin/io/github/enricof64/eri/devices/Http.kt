// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.HttpClient
import io.ktor.client.HttpClientConfig
import io.ktor.client.engine.HttpClientEngine
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.request
import io.ktor.client.request.url
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.CancellationException

/** The settings every device client has: no redirects (a device answers on its own address), no exception for a 4xx or 5xx (the clients read the code). */
fun <T : io.ktor.client.engine.HttpClientEngineConfig> HttpClientConfig<T>.deviceDefaults() {
    followRedirects = false
    expectSuccess = false
}

/** [deviceDefaults] plus bounded waits: the clients of the real platform engines (a test engine has no sockets to time out). */
fun <T : io.ktor.client.engine.HttpClientEngineConfig> HttpClientConfig<T>.deviceTimeouts() {
    deviceDefaults()
    install(HttpTimeout) { connectTimeoutMillis = 5_000; requestTimeoutMillis = 60_000; socketTimeoutMillis = 60_000 }
}

/** A client over [engine] with [deviceDefaults] (tests, and hosts that bring their own engine). */
fun deviceHttpClient(engine: HttpClientEngine): HttpClient = HttpClient(engine) { deviceDefaults() }

/** The platform engine (OkHttp on Android, Darwin on iOS) with [deviceTimeouts]. */
expect fun platformDeviceHttpClient(): HttpClient

internal class DeviceReply(val status: Int, val bytes: ByteArray, private val headers: io.ktor.http.Headers) {
    fun header(name: String): String? = headers[name]
    val text: String get() = bytes.decodeToString()
}

/** One request to a device: LAN guard first, answer capped, every failure turned into a [DeviceError]. */
internal class DeviceHttp(private val http: HttpClient, private val dev: NetDevice) {
    init { if (!LanGuard.isLan(dev.host)) throw DeviceError.NotLan() }

    fun abs(path: String): String = dev.scheme + "://" + NetDevice.hostForUrl(dev.host) + ":" + dev.port + "/" + path.trimStart('/')

    suspend fun call(method: HttpMethod, path: String, maxBytes: Int = 1 shl 20, configure: HttpRequestBuilder.() -> Unit = {}): DeviceReply {
        val r: HttpResponse = try {
            http.request { url(abs(path)); this.method = method; configure() }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw classify(e)
        }
        val status = r.status.value
        if (status == HttpStatusCode.Unauthorized.value || status == HttpStatusCode.Forbidden.value) throw DeviceError.NeedsPassword()
        val len = r.headers["Content-Length"]?.toLongOrNull()
        if (len != null && len > maxBytes) throw DeviceError.TooLarge()
        val body = try { r.bodyAsBytes() } catch (e: CancellationException) { throw e } catch (e: Exception) { throw classify(e) }
        if (body.size > maxBytes) throw DeviceError.TooLarge()
        return DeviceReply(status, body, r.headers)
    }

    private fun classify(e: Exception): DeviceError {
        val n = (e::class.simpleName ?: "") + " " + (e.message ?: "")
        return when {
            "imeout" in n -> DeviceError.Timeout()
            "ertificate" in n || "SSL" in n || "TLS" in n || "trust" in n -> DeviceError.CertificateNotTrusted()
            else -> DeviceError.Unreachable()
        }
    }
}
