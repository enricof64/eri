// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.download

// «Solo Wi-Fi» deciso sulla rete VERA, non su quella che Android dichiara attiva.
//
// Con una VPN accesa (per esempio Tailscale sempre attivo) la rete attiva è la
// VPN: le sue capability sono quelle che decide l'app VPN — trasporto VPN, e
// NOT_METERED solo se la VPN lo dichiara (VpnService.Builder.setMetered, da
// Android 10 di default una VPN è «a consumo»). Il vecchio controllo
// `NET_CAPABILITY_NOT_METERED` sulla rete attiva poteva quindi dire «non sei
// in Wi-Fi» stando in Wi-Fi. Qui si guarda la rete fisica sotto: se c'è un
// Wi-Fi o un Ethernet con Internet, si scarica.

enum class NetTransport { WIFI, ETHERNET, CELLULAR, VPN, BLUETOOTH, OTHER }

/** Una rete come la vede Android, ridotta a quello che serve qui. */
data class NetInfo(
    val transports: Set<NetTransport>,
    val internet: Boolean,
    /** Android ha verificato che Internet risponde davvero (captive portal ecc.). */
    val validated: Boolean = internet,
    val notMetered: Boolean = false,
) {
    val isVpn: Boolean get() = NetTransport.VPN in transports
    val isWifiLike: Boolean get() = NetTransport.WIFI in transports || NetTransport.ETHERNET in transports
}

object NetworkPolicy {
    /**
     * [active] = la rete predefinita (con una VPN accesa è la VPN);
     * [physical] = le reti fisiche con Internet (non VPN) che il telefono ha adesso.
     * null = si può scaricare, altrimenti il motivo per aspettare.
     */
    fun decide(wifiOnly: Boolean, active: NetInfo?, physical: List<NetInfo>): DownloadError? {
        val real = physical.filter { !it.isVpn && it.internet }
        val activeOk = active != null && active.internet
        if (!activeOk && real.isEmpty()) return DownloadError.NO_NETWORK
        if (!wifiOnly) return null
        // Rete attiva fisica: decide lei (è quella su cui passano i byte).
        if (active != null && !active.isVpn && active.internet) {
            return if (active.isWifiLike) null else DownloadError.METERED
        }
        // Sotto una VPN (o senza rete attiva nota): conta la rete fisica.
        if (real.any { it.isWifiLike && it.validated }) return null
        if (real.any { it.isWifiLike }) return null
        if (real.isEmpty() && active?.isVpn == true) {
            // Non si vede nulla sotto la VPN (permessi/OEM): ci si fida di quel che dichiara la VPN.
            return if (active.notMetered || NetTransport.WIFI in active.transports) null else DownloadError.METERED
        }
        return DownloadError.METERED
    }
}
