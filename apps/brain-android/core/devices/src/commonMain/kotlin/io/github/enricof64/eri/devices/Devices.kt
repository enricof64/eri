// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.github.enricof64.eri.shared.profile.SecretStorage
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json

enum class DeviceKind { SCANNER, PRINTER }

/**
 * A scanner or a printer on the local network: what discovery finds, what the person adds by address and what the app saves. It holds no
 * secret (v1 devices have no password): name, address, how to talk to it and the hints that came with the announcement.
 * [root] is the HTTP path of the service: `eSCL` for a scanner, `ipp/print` for a printer.
 */
@Serializable
data class NetDevice(
    val id: String,
    val kind: DeviceKind,
    val name: String,
    val host: String,
    val port: Int,
    val tls: Boolean = false,
    val root: String = if (kind == DeviceKind.SCANNER) "eSCL" else "ipp/print",
    val uuid: String? = null,
    /** The make and model announced by the device (`ty`), if any; [name] is what the person calls it. */
    val model: String? = null,
    /** Printers: the document formats announced (`pdl`), e.g. `application/pdf`. */
    val formats: List<String> = emptyList(),
    val duplex: Boolean = false,
) {
    val scheme: String get() = if (tls) "https" else "http"
    val baseUrl: String get() = "$scheme://${hostForUrl(host)}:$port/" + root.trim('/') + "/"
    /** The `ipp:` / `ipps:` URI that goes in `printer-uri`. */
    val ippUri: String get() = (if (tls) "ipps" else "ipp") + "://${hostForUrl(host)}:$port/" + root.trim('/')

    /** Same physical device: the UUID when both have one, otherwise host and port. */
    fun sameDeviceAs(o: NetDevice): Boolean =
        kind == o.kind && (if (uuid != null && o.uuid != null) uuid.equals(o.uuid, ignoreCase = true) else host.equals(o.host, ignoreCase = true) && port == o.port)

    companion object {
        fun hostForUrl(h: String) = if (':' in h && !h.startsWith("[")) "[$h]" else h
    }
}

/**
 * Whether [host] is an address on a local network. A scanner is only ever talked to on the LAN: the clients refuse anything else, so a
 * typo or a hostile announcement cannot make the app send a scan or a request over the internet. IPv4 private ranges, link-local,
 * the carrier-grade range Tailscale uses, loopback (tests, the desktop), the documentation range 192.0.2.0/24, IPv6 link-local and
 * unique-local, and `.local` names.
 */
object LanGuard {
    fun isLan(host: String): Boolean {
        val h = host.trim().trimStart('[').trimEnd(']').substringBefore('%').lowercase()
        if (h.isEmpty()) return false
        if (h == "localhost" || h.endsWith(".local") || h.endsWith(".local.")) return true
        val v4 = ipv4(h)
        if (v4 != null) {
            val (a, b) = v4[0] to v4[1]
            // 192.0.2.0/24 is the documentation range (RFC 5737): it is never routed to a real host, so accepting it lets the tests and the
            // examples use invented addresses without opening anything
            return a == 10 || a == 127 || (a == 172 && b in 16..31) || (a == 192 && b == 168) || (a == 169 && b == 254) || (a == 100 && b in 64..127) ||
                (a == 192 && b == 0 && v4[2] == 2)
        }
        if (':' in h) {
            if (h == "::1") return true
            // ::ffff:a.b.c.d (IPv4 mapped): judge the IPv4 part
            if (h.startsWith("::ffff:")) return ipv4(h.removePrefix("::ffff:"))?.let { isLan(it.joinToString(".")) } ?: false
            val first = h.substringBefore(':').ifEmpty { "0" }.toIntOrNull(16) ?: return false
            return (first and 0xFFC0) == 0xFE80 || (first and 0xFE00) == 0xFC00
        }
        return false
    }

    private fun ipv4(h: String): List<Int>? {
        val p = h.split('.')
        if (p.size != 4) return null
        val n = p.map { it.toIntOrNull() ?: return null }
        return if (n.all { it in 0..255 }) n else null
    }
}

/** What goes wrong with a device, in the few ways the person can act on. The screens turn each into a plain sentence. */
sealed class DeviceError(message: String) : Exception(message) {
    class NotLan : DeviceError("not a local address")
    class Unreachable : DeviceError("unreachable")
    class Timeout : DeviceError("timeout")
    class Busy : DeviceError("busy")
    class PaperJam : DeviceError("paper jam")
    class FeederEmpty : DeviceError("feeder empty")
    class CoverOpen : DeviceError("cover open")
    class OutOfPaper : DeviceError("out of paper")
    class Stopped : DeviceError("stopped")
    class NeedsPassword : DeviceError("needs a password")
    class CertificateNotTrusted : DeviceError("certificate not trusted")
    class NotSupported(what: String) : DeviceError("not supported: $what")
    class Refused(val status: Int) : DeviceError("refused with $status")
    class Protocol(what: String) : DeviceError("protocol: $what")
    class TooLarge : DeviceError("answer too large")
}

/**
 * The saved scanners and printers: one JSON list under one key of a [SecretStorage] (encrypted on Android, Keychain on iOS), like the
 * other app preferences. Saving the same physical device again updates it (a new address after a DHCP change) instead of duplicating it.
 */
class SavedDevices(private val store: SecretStorage, private val key: String = "eri.devices.saved") {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    fun all(): List<NetDevice> {
        val raw = store.get(key) ?: return emptyList()
        return try { json.decodeFromString(ListSerializer(NetDevice.serializer()), raw) } catch (e: Exception) { emptyList() }
    }

    fun of(kind: DeviceKind): List<NetDevice> = all().filter { it.kind == kind }

    /** Adds [d], or updates the saved one it is the same device as (the person's own name is kept). Returns the saved device. */
    fun save(d: NetDevice): NetDevice {
        val list = all().toMutableList()
        val at = list.indexOfFirst { it.sameDeviceAs(d) }
        val out = if (at >= 0) d.copy(id = list[at].id, name = list[at].name) else d
        if (at >= 0) list[at] = out else list.add(out)
        write(list)
        return out
    }

    fun rename(id: String, name: String): Boolean {
        val n = name.trim().take(80)
        if (n.isEmpty()) return false
        val list = all().toMutableList()
        val at = list.indexOfFirst { it.id == id }
        if (at < 0) return false
        list[at] = list[at].copy(name = n)
        write(list)
        return true
    }

    fun forget(id: String) { write(all().filterNot { it.id == id }) }

    fun isSaved(d: NetDevice): Boolean = all().any { it.sameDeviceAs(d) }

    private fun write(list: List<NetDevice>) {
        if (list.isEmpty()) store.remove(key) else store.put(key, json.encodeToString(ListSerializer(NetDevice.serializer()), list))
    }
}
