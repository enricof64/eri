// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.calls

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer

/**
 * Registro dei file già mandati, per NOME (idempotenza lato telefono: anche il
 * server deduplica per nome, ma così non si ricarica un'ora di audio a ogni
 * scansione). Tenuto corto: gli ultimi [cap] nomi, i più vecchi escono.
 */
class UploadLedger(
    private val kv: KeyValueStorage,
    private val key: String = "calls.uploaded",
    private val cap: Int = 3000,
) {
    private val ser = ListSerializer(String.serializer())

    private fun load(): List<String> =
        kv.getString(key)?.let { runCatching { BrainJson.decodeFromString(ser, it) }.getOrNull() } ?: emptyList()

    fun contains(fileName: String): Boolean = fileName in load()

    /** `false` se c'era già (nessuna modifica). */
    fun mark(fileName: String): Boolean {
        val cur = load()
        if (fileName in cur) return false
        val next = (cur + fileName).takeLast(cap)
        kv.putString(key, BrainJson.encodeToString(ser, next))
        return true
    }

    fun size(): Int = load().size

    fun clear() = kv.putString(key, null)
}
