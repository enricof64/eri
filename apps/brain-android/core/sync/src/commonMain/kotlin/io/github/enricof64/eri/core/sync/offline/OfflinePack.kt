// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Contact
import io.github.enricof64.eri.shared.model.LenientIdSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * The pocket pack of `GET /v1/app/offline-pack` (SPEC 898, `version: 1`): one JSON the app keeps on the phone so the person's own
 * data answers without the server. The sections reuse the models the online screens already read, so a screen shows pack data
 * through the code it has.
 */
@Serializable
data class OfflinePack(
    val version: Int = 0,
    @SerialName("generated_at") val generatedAt: String = "",
    /** An ISO UTC instant: pass it back as `since` for an incremental pull. */
    val cursor: String = "",
    @SerialName("user_id") val userId: String = "",
    val incremental: Boolean = false,
    val truncated: Boolean = false,
    /** Section name -> server error code. A failed section comes back EMPTY, so it must never replace what is stored. */
    val errors: Map<String, String> = emptyMap(),
    /** The persona text (a string today; kept as an element so a different shape never fails the whole pack). */
    val person: JsonElement? = null,
    val contacts: List<Contact> = emptyList(),
    val memories: PackMemories = PackMemories(),
    val tasks: List<BrainTask> = emptyList(),
    val calendar: List<CalendarEvent> = emptyList(),
    val documents: List<PackDocRef> = emptyList(),
) {
    val personText: String get() = (person as? JsonPrimitive)?.contentOrNull.orEmpty()
}

@Serializable
data class PackMemories(
    val pinned: List<PackMemory> = emptyList(),
    val recent: List<PackMemory> = emptyList(),
)

@Serializable
data class PackMemory(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    val text: String = "",
    val category: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("updated_at") val updatedAt: String? = null,
)

/** A key document marked by tag: the app opens its text online with `GET /v1/app/documents/{id}`. */
@Serializable
data class PackDocRef(
    @SerialName("doc_id") @Serializable(with = LenientIdSerializer::class) val docId: String = "",
    val title: String? = null,
    val source: String? = null,
    val note: String = "",
)

/** What the device keeps for one profile: the merged pack and when it was last pulled (epoch ms, device clock). */
@Serializable
data class StoredPack(
    val pack: OfflinePack,
    /** When the last pull (full or incremental) succeeded. Drives the staleness banner. */
    @SerialName("saved_at_ms") val savedAtMs: Long,
    /** When the last FULL pull succeeded: deletions are only seen by a full pull, so incremental ones do not reset it. */
    @SerialName("full_at_ms") val fullAtMs: Long,
)
