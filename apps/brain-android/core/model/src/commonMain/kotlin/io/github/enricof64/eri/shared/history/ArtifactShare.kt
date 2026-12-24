// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** `GET /v1/artifact-share/config`: whether «Share with a link» is offered, and why not (`reason`: not_configured, not_allowed, links_off). */
@Serializable
data class ArtifactShareConfig(
    val enabled: Boolean = false,
    val reason: String = "",
    @SerialName("max_days") val maxDays: Int = 90,
    @SerialName("default_days") val defaultDays: Int = 7,
    val folder: String = "",
    @SerialName("password_min") val passwordMin: Int = 12,
)

@Serializable
data class ArtifactShareInfo(val id: String = "", val url: String = "", val expires: Double? = null)

@Serializable
data class ArtifactShareSaved(val name: String = "", val path: String = "", val reused: Boolean = false)

/** The answer of the create call. `password` is here ONCE: it is never stored, on the server or in the app. */
@Serializable
data class ArtifactShareMade(
    val share: ArtifactShareInfo = ArtifactShareInfo(),
    val password: String = "",
    val generated: Boolean = true,
    val saved: List<ArtifactShareSaved> = emptyList(),
    val extras: List<String> = emptyList(),
    val days: Int = 7,
)

/** One live link of an artifact (`GET /v1/artifacts/{id}/share-links`). */
@Serializable
data class ArtifactShareLink(
    val id: String = "",
    val url: String = "",
    val version: Int = 0,
    val names: List<String> = emptyList(),
    val expires: Double = 0.0,
    val downloads: Int? = null,
    @SerialName("max_downloads") val maxDownloads: Int? = null,
)

@Serializable
data class ArtifactShareLinks(val links: List<ArtifactShareLink> = emptyList())
