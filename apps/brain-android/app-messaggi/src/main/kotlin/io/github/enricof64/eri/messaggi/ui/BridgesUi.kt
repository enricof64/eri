// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.shared.model.BridgeInfo

/** What the list and Settings need to manage the bridges that can be linked from the app (Instagram today; Google Messages keeps
 * its own status and re-link, SPEC §352/§363). Empty when the server offers none: the UI then shows nothing for them. */
data class BridgesUi(
    val items: List<BridgeInfo> = emptyList(),
    val onLogin: (bridgeId: String) -> Unit = {},
    val onLogout: (bridgeId: String) -> Unit = {},
) {
    /** The bridges this screen can log in to: not Google Messages (its own flow), and only with a method to offer. */
    val manageable: List<BridgeInfo> get() = items.filter { it.id != "gmessages" && offeredLoginMethods(it.loginMethods).isNotEmpty() }

    /** Only confirmed `expired` ones raise the banner. */
    val expired: List<BridgeInfo> get() = manageable.filter { isBridgeExpired(it) }
}
