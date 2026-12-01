// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.SystemClock
import android.util.Log

/**
 * [ServerReachability] fed by Android's default-network callback (needs
 * ACCESS_NETWORK_STATE, a normal permission). Shared by Second Brain (Assist
 * router) and ERI Chat (offline mode), so both decide "offline" the same way.
 */
open class NetworkReachability(context: Context, backoffMs: Long = 60_000) :
    ServerReachability(backoffMs, clock = { SystemClock.elapsedRealtime() }) {

    private val cm = context.applicationContext.getSystemService(ConnectivityManager::class.java)

    @Volatile var unmetered = false
        private set

    init {
        runCatching {
            cm?.getNetworkCapabilities(cm.activeNetwork)?.let(::apply) ?: onNetwork(false)
            cm?.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = apply(caps)
                override fun onLost(network: Network) {
                    unmetered = false
                    onNetwork(false)
                }
            })
        }.onFailure { Log.w(TAG, "network monitor not running: ${it.message}") }
    }

    private fun apply(caps: NetworkCapabilities) {
        unmetered = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
        onNetwork(
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
                caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED),
        )
    }

    companion object {
        const val TAG = "BrainReachability"
    }
}
