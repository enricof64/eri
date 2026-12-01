// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import kotlin.concurrent.Volatile
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Why the server is not reachable. */
enum class Unreachable {
    /** No validated network at all (airplane mode, no signal). */
    NO_NETWORK,
    /** A network, but the last connection to the server failed recently (LAN/VPN-only server, server down). */
    SERVER_NOT_RESPONDING,
}

/**
 * "Can we talk to the server?" — the one rule every app of the family uses
 * (Assist router, ERI Chat offline mode). Two signals:
 *  1. the platform: there is a network with VALIDATED internet;
 *  2. the server itself: the last connection failed less than [backoffMs]
 *     ago → behave as offline for a while (a validated network is not enough
 *     to reach a server that lives on a LAN or a VPN).
 * Pure: the Android network callback feeds [onNetwork] (see `NetworkReachability`).
 */
open class ServerReachability(
    private val backoffMs: Long = 60_000,
    private val clock: () -> Long,
) {
    @Volatile private var validated = true
    @Volatile private var serverFailAt = 0L
    private val _online = MutableStateFlow(true)

    /** Becomes true when the server is worth trying again (offline queues drain there). */
    val onlineFlow: StateFlow<Boolean> = _online.asStateFlow()

    fun onNetwork(validated: Boolean) {
        this.validated = validated
        publish()
    }

    fun online(): Boolean = validated && (serverFailAt == 0L || clock() - serverFailAt > backoffMs)

    /** Why [online] is false (null when online). */
    fun unreachable(): Unreachable? = when {
        !validated -> Unreachable.NO_NETWORK
        !online() -> Unreachable.SERVER_NOT_RESPONDING
        else -> null
    }

    fun markServerFailure() {
        serverFailAt = clock().coerceAtLeast(1)
        publish()
    }

    fun markServerOk() {
        serverFailAt = 0
        publish()
    }

    /** Re-evaluates the back-off (callers poll it after [backoffMs]). */
    fun publish() {
        _online.value = online()
    }
}
