// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** One image model the person may pick in the composer's image mode (SPEC §712). No key, URL or price: only a label and «paid». */
@Serializable
data class ImageModelInfo(
    val id: String,
    val label: String = "",
    /** Billed: the composer says so, and the server asks for a yes before drawing. */
    val paid: Boolean = false,
    @SerialName("default") val isDefault: Boolean = false,
) {
    val title: String get() = label.ifBlank { id }
}

/** `GET /v1/app/image-models`: whether this person is offered «Generate image», and with which models. Off = [enabled] false. */
@Serializable
data class ImageModelOffer(
    val enabled: Boolean = false,
    val default: String = "",
    val models: List<ImageModelInfo> = emptyList(),
) {
    /** The entry is shown only when the server says so and names at least one model. */
    val offered: Boolean get() = enabled && models.isNotEmpty()
}
