// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.download

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.util.Log
import io.github.enricof64.eri.shared.download.DownloadError
import io.github.enricof64.eri.shared.download.NetInfo
import io.github.enricof64.eri.shared.download.NetTransport
import io.github.enricof64.eri.shared.download.NetworkPolicy
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import java.util.concurrent.ConcurrentHashMap

/**
 * Le reti del telefono per «solo Wi-Fi» (decisione in [NetworkPolicy], VPN-aware):
 * - la rete predefinita (con Tailscale acceso è la VPN);
 * - le reti FISICHE con Internet: una NetworkRequest di default ha
 *   NOT_VPN, quindi qui arrivano Wi-Fi/dati/Ethernet anche sotto la VPN.
 * Ogni cambio incrementa [changes]: lo scaricatore ricontrolla solo lì.
 */
class NetworkWatcher(context: Context) {
    private val cm = context.getSystemService(ConnectivityManager::class.java)
    @Volatile private var active: NetworkCapabilities? = null
    private val physical = ConcurrentHashMap<Network, NetworkCapabilities>()
    private val changes = MutableStateFlow(0L)

    init {
        runCatching {
            active = cm?.getNetworkCapabilities(cm.activeNetwork)
            cm?.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                    val before = active?.let(::info)
                    active = caps
                    if (before != info(caps)) bump()
                }
                override fun onLost(network: Network) { active = null; bump() }
            })
            cm?.registerNetworkCallback(
                NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(),
                object : ConnectivityManager.NetworkCallback() {
                    override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                        val before = physical.put(network, caps)?.let(::info)
                        if (before != info(caps)) bump()
                    }
                    override fun onLost(network: Network) { physical.remove(network); bump() }
                },
            )
        }.onFailure { Log.w(TAG, "monitor di rete non attivo: ${it.message}") }
    }

    private fun bump() = changes.update { it + 1 }

    /** Forza un ricontrollo (es. l'utente ha tolto «solo Wi-Fi» mentre un download aspettava). */
    fun poke() = bump()

    fun block(wifiOnly: Boolean): DownloadError? {
        val a = (active ?: runCatching { cm?.getNetworkCapabilities(cm.activeNetwork) }.getOrNull())?.let(::info)
        return NetworkPolicy.decide(wifiOnly, a, physical.values.map(::info))
    }

    /** Per i log: «attiva=[VPN, WIFI] fisiche=[WIFI]». */
    fun describe(): String =
        "attiva=${active?.let { info(it).transports } ?: "nessuna"} fisiche=${physical.values.map { info(it).transports }}"

    /**
     * Ritorna al prossimo cambio di rete, lasciando assestare 1,5 s (un cambio
     * Wi-Fi ↔ dati o la VPN che si ricollega passano per stati intermedi).
     */
    suspend fun awaitChange() {
        val seen = changes.value
        changes.first { it != seen }
        delay(1_500)
    }

    private fun info(c: NetworkCapabilities) = NetInfo(
        transports = buildSet {
            if (c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) add(NetTransport.WIFI)
            if (c.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) add(NetTransport.ETHERNET)
            if (c.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) add(NetTransport.CELLULAR)
            if (c.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) add(NetTransport.VPN)
            if (c.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH)) add(NetTransport.BLUETOOTH)
            if (isEmpty()) add(NetTransport.OTHER)
        },
        internet = c.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET),
        validated = c.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED),
        notMetered = c.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED),
    )

    companion object {
        const val TAG = "BrainDownload"
    }
}
