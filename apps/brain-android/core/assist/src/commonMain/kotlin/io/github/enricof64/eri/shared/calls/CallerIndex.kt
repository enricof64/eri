// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.calls

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.CallerIndexEntry
import io.github.enricof64.eri.shared.model.CallerIndexResponse

/**
 * Indice locale numero → contatto, sincronizzato dal server: la scheda del
 * chiamante compare all'istante e anche senza rete. Più contatti con lo stesso
 * numero (un fisso condiviso, un doppione in Monica) → tutti candidati.
 */
class CallerIndex(val entries: List<CallerIndexEntry> = emptyList(), val generatedAt: String? = null) {
    private val byKey: Map<String, List<CallerIndexEntry>> = entries.groupBy { it.key }

    val size: Int get() = entries.size

    fun lookup(number: String?): List<CallerIndexEntry> {
        val k = PhoneNumbers.matchKey(number) ?: return emptyList()
        return byKey[k].orEmpty()
    }

    /** Escluso se ALMENO uno dei contatti con quel numero è escluso (nel dubbio, privacy). */
    fun isExcluded(number: String?): Boolean = lookup(number).any { it.excluded }

    fun toJson(): String = BrainJson.encodeToString(
        CallerIndexResponse.serializer(), CallerIndexResponse(generatedAt = generatedAt, entries = entries),
    )

    companion object {
        fun from(resp: CallerIndexResponse): CallerIndex =
            CallerIndex(resp.entries.filter { it.key.length == 9 }, resp.generatedAt)

        fun fromJson(text: String?): CallerIndex = text?.let {
            runCatching { from(BrainJson.decodeFromString(CallerIndexResponse.serializer(), it)) }.getOrNull()
        } ?: CallerIndex()
    }
}
