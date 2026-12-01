// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ImageModelInfo
import io.github.enricof64.eri.shared.history.ImageModelOffer

/**
 * The composer's «Generate image» mode (SPEC §712): what the server offers ([offer]), whether the mode is on for the next
 * message ([active]) and the model picked ([picked], null = the server's default). Like «Deep Search» it lasts one message.
 */
data class ImageModeUi(
    val offer: ImageModelOffer = ImageModelOffer(),
    val active: Boolean = false,
    val picked: String? = null,
) {
    /** The «+» menu shows the entry only when the server offers it. */
    val offered: Boolean get() = offer.offered

    /** The mode is on, and the server still offers it. */
    val on: Boolean get() = active && offered

    /** The model that will draw: the pick if the server still lists it, else the default, else the first. */
    val model: ImageModelInfo?
        get() = offer.models.firstOrNull { it.id == picked }
            ?: offer.models.firstOrNull { it.id == offer.default }
            ?: offer.models.firstOrNull()

    /** The picker is shown only with a real choice. */
    val canPick: Boolean get() = offer.models.size > 1
}
