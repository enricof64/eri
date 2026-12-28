// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.launch

/**
 * mDNS browsing with the platform's `NsdManager` (no multicast lock needed: the system daemon does the multicast, not this process).
 * Each found service is resolved one at a time (older Android versions refuse two resolves at once) and emitted with its TXT record.
 * Cancel the collection to stop: every listener is unregistered. Needs no runtime permission on the devices tried by the platform
 * documentation; Wi-Fi must be on and, on some networks, multicast between devices allowed (guest networks often block it: add by address).
 */
class AndroidDeviceDiscovery(context: Context) : DeviceDiscovery {
    private val nsd = context.applicationContext.getSystemService(Context.NSD_SERVICE) as NsdManager

    @Suppress("DEPRECATION")
    override fun browse(): Flow<DiscoveredService> = callbackFlow {
        val toResolve = Channel<Pair<String, NsdServiceInfo>>(Channel.UNLIMITED)
        val listeners = mutableListOf<NsdManager.DiscoveryListener>()
        for (type in Discovery.SERVICE_TYPES) {
            val l = object : NsdManager.DiscoveryListener {
                override fun onDiscoveryStarted(serviceType: String) {}
                override fun onDiscoveryStopped(serviceType: String) {}
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {}
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
                override fun onServiceLost(serviceInfo: NsdServiceInfo) {}
                override fun onServiceFound(serviceInfo: NsdServiceInfo) { toResolve.trySend(type to serviceInfo) }
            }
            try { nsd.discoverServices(type, NsdManager.PROTOCOL_DNS_SD, l); listeners.add(l) } catch (e: Exception) { /* this type is not browsed; the others are */ }
        }
        val worker = launch {
            for ((type, info) in toResolve) {
                val done = Channel<NsdServiceInfo?>(1)
                try {
                    nsd.resolveService(info, object : NsdManager.ResolveListener {
                        override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) { done.trySend(null) }
                        override fun onServiceResolved(serviceInfo: NsdServiceInfo) { done.trySend(serviceInfo) }
                    })
                } catch (e: Exception) { done.trySend(null) }
                val r = done.receive() ?: continue
                val host = r.host?.hostAddress?.takeIf { it.isNotBlank() && '%' !in it } ?: continue
                val txt = r.attributes.mapValues { (_, v) -> v?.decodeToString().orEmpty() }
                trySend(DiscoveredService(type, r.serviceName.orEmpty(), host, r.port, txt))
            }
        }
        awaitClose {
            worker.cancel(); toResolve.close()
            for (l in listeners) try { nsd.stopServiceDiscovery(l) } catch (e: Exception) { }
        }
    }
}
