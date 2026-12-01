// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.download.DownloadError
import io.github.enricof64.eri.shared.download.NetInfo
import io.github.enricof64.eri.shared.download.NetTransport.CELLULAR
import io.github.enricof64.eri.shared.download.NetTransport.ETHERNET
import io.github.enricof64.eri.shared.download.NetTransport.VPN
import io.github.enricof64.eri.shared.download.NetTransport.WIFI
import io.github.enricof64.eri.shared.download.NetworkPolicy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** «Solo Wi-Fi» con Tailscale sempre acceso: si guarda la rete fisica, non la VPN. */
class NetworkPolicyTest {
    private val wifi = NetInfo(setOf(WIFI), internet = true, notMetered = true)
    private val cell = NetInfo(setOf(CELLULAR), internet = true, notMetered = false)
    private val eth = NetInfo(setOf(ETHERNET), internet = true, notMetered = true)
    /** Tailscale: rete VPN, dichiarata «a consumo» (default di Android per le VPN). */
    private val vpnMetered = NetInfo(setOf(VPN), internet = true, notMetered = false)

    @Test fun plainWifiAndEthernetAreAllowed() {
        assertNull(NetworkPolicy.decide(true, wifi, listOf(wifi)))
        assertNull(NetworkPolicy.decide(true, eth, listOf(eth)))
    }

    @Test fun vpnOverWifiIsAllowedEvenIfTheVpnSaysMetered() {
        // Il caso del telefono di prova: prima `NOT_METERED` sulla rete attiva (la VPN) poteva dire «non sei in Wi-Fi».
        assertNull(NetworkPolicy.decide(true, vpnMetered, listOf(wifi)))
        // Wi-Fi + dati entrambi su (Android tiene i dati accesi per il passaggio rapido): conta il Wi-Fi.
        assertNull(NetworkPolicy.decide(true, vpnMetered, listOf(cell, wifi)))
    }

    @Test fun vpnOverCellularIsMetered() {
        assertEquals(DownloadError.METERED, NetworkPolicy.decide(true, vpnMetered, listOf(cell)))
        assertEquals(DownloadError.METERED, NetworkPolicy.decide(true, vpnMetered.copy(notMetered = true), listOf(cell)))
    }

    @Test fun cellularWithoutVpn() {
        assertEquals(DownloadError.METERED, NetworkPolicy.decide(true, cell, listOf(cell)))
        assertNull(NetworkPolicy.decide(false, cell, listOf(cell)), "senza «solo Wi-Fi» i dati vanno bene")
    }

    @Test fun vpnWithNothingVisibleUnderneathTrustsItsCapabilities() {
        // Android ≥ 12 propaga il trasporto sottostante nelle capability della VPN.
        assertNull(NetworkPolicy.decide(true, NetInfo(setOf(VPN, WIFI), internet = true), emptyList()))
        assertEquals(DownloadError.METERED, NetworkPolicy.decide(true, NetInfo(setOf(VPN, CELLULAR), internet = true), emptyList()))
    }

    @Test fun noNetwork() {
        assertEquals(DownloadError.NO_NETWORK, NetworkPolicy.decide(true, null, emptyList()))
        assertEquals(DownloadError.NO_NETWORK, NetworkPolicy.decide(false, null, emptyList()))
        // VPN su ma nessuna rete fisica con Internet e la VPN stessa senza Internet
        assertEquals(DownloadError.NO_NETWORK, NetworkPolicy.decide(false, vpnMetered.copy(internet = false), emptyList()))
    }

    @Test fun wifiWithoutInternetDoesNotCount() {
        val deadWifi = wifi.copy(internet = false)
        assertEquals(DownloadError.METERED, NetworkPolicy.decide(true, vpnMetered, listOf(deadWifi, cell)))
    }
}
