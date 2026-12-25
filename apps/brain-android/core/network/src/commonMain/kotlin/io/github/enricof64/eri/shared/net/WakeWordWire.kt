// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement

/**
 * Wire shapes of the voice-profile contract (docs/dev/voice-profile.md): `GET|PUT /v1/me/voice-profile`
 * (one document per person, speaker half + wake-word half) and `GET /v1/me/wake-word`.
 */
@Serializable
data class WakeTuningWire(val boost: Double, val threshold: Double)

/** The wake-word half. This client never uploads audio: [samples] stays empty. */
@Serializable
data class WakeWordWire(
    val name: String,
    val consentAt: Long,
    val samples: List<JsonElement> = emptyList(),
    val tuning: WakeTuningWire? = null,
    val extraLines: List<String> = emptyList(),
)

@Serializable
data class VoiceProfileDoc(
    val version: Long = 0,
    val updatedAt: Long = 0,
    /** The speaker-ID half belongs to the speaker module; carried opaquely, never touched here. */
    val speaker: JsonElement? = null,
    val wakeWord: WakeWordWire? = null,
)

@Serializable
data class WakePackWire(val id: String = "", val bpeSha256: String = "")

/** `GET /v1/me/wake-word`. [keywords] is null when the assistant is called by the platform name (keep «Hey ERI»). */
@Serializable
data class WakeWordSpecWire(
    val generator: Int = 0,
    val source: String = "",
    val name: String = "",
    val label: String = "",
    val keywords: String? = null,
    val enrolled: Boolean = false,
    val profileVersion: Long = 0,
    val pack: WakePackWire? = null,
    @SerialName("fallback") val fallback: JsonElement? = null,
)

/** What a read of the voice-profile document found. */
sealed interface VoiceProfileRead {
    data class Doc(val doc: VoiceProfileDoc) : VoiceProfileRead
    data class NotModified(val version: Long) : VoiceProfileRead
    /** 404: nothing stored; [version] is the server's counter (it still goes up after a delete). */
    data class None(val version: Long) : VoiceProfileRead
}
