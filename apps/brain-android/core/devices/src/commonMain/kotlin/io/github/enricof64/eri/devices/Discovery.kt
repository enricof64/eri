// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.HttpClient
import kotlinx.coroutines.flow.Flow

/** A service announced by mDNS / DNS-SD, as a platform browser hands it over after resolving it. */
class DiscoveredService(
    /** `_uscan._tcp`, `_uscans._tcp`, `_ipp._tcp` or `_ipps._tcp` (a trailing dot or `.local` is ignored). */
    val type: String,
    val name: String,
    val host: String,
    val port: Int,
    val txt: Map<String, String> = emptyMap(),
)

/** Finds devices on the network. Cold: collecting starts the browse, cancelling the collection stops it. The platform has the implementation. */
interface DeviceDiscovery {
    fun browse(): Flow<DiscoveredService>
}

object Discovery {
    val SERVICE_TYPES = listOf("_uscan._tcp", "_uscans._tcp", "_ipp._tcp", "_ipps._tcp")

    /** The device an announcement stands for; null for a type we do not use, a missing address or a non-LAN address. */
    fun toDevice(s: DiscoveredService): NetDevice? {
        val t = s.type.lowercase().removeSuffix(".").removeSuffix(".local").removeSuffix(".")
        val kind = when (t) { "_uscan._tcp", "_uscans._tcp" -> DeviceKind.SCANNER; "_ipp._tcp", "_ipps._tcp" -> DeviceKind.PRINTER; else -> return null }
        if (s.host.isBlank() || s.port !in 1..65535 || !LanGuard.isLan(s.host)) return null
        val txt = s.txt.mapKeys { it.key.lowercase() }
        val tls = t.endsWith("s._tcp")
        val root = if (kind == DeviceKind.SCANNER) (txt["rs"]?.trim('/')?.takeIf { it.isNotEmpty() && ".." !in it } ?: "eSCL")
                   else (txt["rp"]?.trim('/')?.takeIf { it.isNotEmpty() && ".." !in it } ?: "ipp/print")
        val uuid = txt["uuid"]?.trim()?.takeIf { it.isNotEmpty() }
        val model = (txt["ty"] ?: txt["mdl"])?.trim()?.takeIf { it.isNotEmpty() }
        return NetDevice(
            id = "d-" + (uuid ?: "${s.host}-${s.port}").lowercase().filter { it.isLetterOrDigit() || it == '-' }.take(48),
            kind = kind, name = s.name.ifBlank { model ?: s.host }.take(80), host = s.host, port = s.port, tls = tls, root = root,
            uuid = uuid, model = model,
            formats = (txt["pdl"] ?: "").split(',').map { it.trim().lowercase() }.filter { it.isNotEmpty() },
            duplex = txt["duplex"].equals("T", true) || txt["duplex"].equals("true", true),
        )
    }

    /** Merges announcements: a printer is often announced under several types and a scanner under http and https; the same device is kept once, https first. */
    fun merge(found: List<NetDevice>): List<NetDevice> {
        val out = mutableListOf<NetDevice>()
        for (d in found.sortedByDescending { it.tls }) if (out.none { it.sameDeviceAs(d) }) out.add(d)
        return out.sortedWith(compareBy({ it.kind }, { it.name.lowercase() }))
    }
}

/**
 * Add by address when discovery does not reach the device (another subnet, Tailscale, multicast filtered): asks the usual places and reports
 * what answered. Nothing is saved here.
 */
class DeviceProbe(private val http: HttpClient) {
    suspend fun probe(hostInput: String): List<NetDevice> {
        val (host, port) = split(hostInput)
        if (!LanGuard.isLan(host)) throw DeviceError.NotLan()
        val found = mutableListOf<NetDevice>()
        val scannerPorts = if (port != null) listOf(port to false, port to true) else listOf(80 to false, 443 to true, 8080 to false)
        for ((p, tls) in scannerPorts) {
            val d = NetDevice(id = "m-$host-$p", kind = DeviceKind.SCANNER, name = host, host = host, port = p, tls = tls)
            try {
                val caps = EsclClient(http, d).capabilities()
                found.add(d.copy(name = caps.makeAndModel ?: host, uuid = caps.uuid, model = caps.makeAndModel)); break
            } catch (e: DeviceError.NotLan) { throw e } catch (e: DeviceError) { }
        }
        val printerPorts = if (port != null) listOf(port to false, port to true) else listOf(631 to false, 631 to true, 80 to false)
        for ((p, tls) in printerPorts) {
            val d = NetDevice(id = "m-$host-$p-p", kind = DeviceKind.PRINTER, name = host, host = host, port = p, tls = tls)
            try {
                val info = IppClient(http, d).info()
                found.add(d.copy(name = info.name ?: host, model = info.name, formats = info.formats, duplex = info.duplex)); break
            } catch (e: DeviceError.NotLan) { throw e } catch (e: DeviceError) { }
        }
        return found
    }

    /** `192.0.2.9`, `192.0.2.9:8080`, `printer.local`, `[fe80::1]:631`, with or without a scheme or path. */
    fun split(input: String): Pair<String, Int?> {
        var s = input.trim().substringAfter("://").substringBefore('/')
        if (s.startsWith("[")) {
            val e = s.indexOf(']')
            if (e > 0) return s.substring(1, e) to s.substring(e + 1).removePrefix(":").toIntOrNull()
        }
        if (s.count { it == ':' } == 1) { val p = s.substringAfter(':').toIntOrNull(); s = s.substringBefore(':'); return s to p }
        return s to null
    }
}
