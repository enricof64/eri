// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import platform.Foundation.NSData
import platform.Foundation.NSNetService
import platform.Foundation.NSNetServiceBrowser
import platform.Foundation.NSNetServiceBrowserDelegateProtocol
import platform.Foundation.NSNetServiceDelegateProtocol
import platform.Foundation.NSString
import platform.Foundation.NSUTF8StringEncoding
import platform.Foundation.create
import platform.darwin.NSObject

/**
 * Bonjour browsing with `NSNetServiceBrowser`. The first use shows the system "local network" question; the services browsed must be listed
 * in the app's `NSBonjourServices` (Info.plist). A resolved service is reported by its `.local` host name (the system resolves it when the
 * request is made), with its TXT record. Cancel the collection to stop.
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
class IosDeviceDiscovery : DeviceDiscovery {
    override fun browse(): Flow<DiscoveredService> = callbackFlow {
        val keep = mutableListOf<Any>() // the browsers and services are held here: the system keeps its delegates weakly
        val resolver = object : NSObject(), NSNetServiceDelegateProtocol {
            override fun netServiceDidResolveAddress(sender: NSNetService) {
                val host = sender.hostName?.trimEnd('.') ?: return
                val txt = HashMap<String, String>()
                sender.TXTRecordData()?.let { data ->
                    val dict = NSNetService.dictionaryFromTXTRecordData(data)
                    for ((k, v) in dict) {
                        val key = k as? String ?: continue
                        val value = (v as? NSData)?.let { NSString.create(data = it, encoding = NSUTF8StringEncoding)?.toString() } ?: ""
                        txt[key] = value
                    }
                }
                trySend(DiscoveredService(sender.type.trimEnd('.'), sender.name, host, sender.port.toInt(), txt))
            }
            override fun netService(sender: NSNetService, didNotResolve: Map<Any?, *>) {}
        }
        keep.add(resolver)
        val finder = object : NSObject(), NSNetServiceBrowserDelegateProtocol {
            override fun netServiceBrowser(browser: NSNetServiceBrowser, didFindService: NSNetService, moreComing: Boolean) {
                didFindService.delegate = resolver
                keep.add(didFindService)
                didFindService.resolveWithTimeout(5.0)
            }
        }
        keep.add(finder)
        val browsers = Discovery.SERVICE_TYPES.map { t ->
            NSNetServiceBrowser().also { b -> b.delegate = finder; b.searchForServicesOfType("$t.", inDomain = "local."); keep.add(b) }
        }
        awaitClose { for (b in browsers) b.stop(); keep.clear() }
    }
}
