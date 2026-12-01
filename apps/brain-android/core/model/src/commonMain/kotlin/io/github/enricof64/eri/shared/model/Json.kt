// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.KSerializer
import kotlinx.serialization.descriptors.PrimitiveKind
import kotlinx.serialization.descriptors.PrimitiveSerialDescriptor
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonDecoder
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * La configurazione JSON unica dell'app.
 *
 * - `ignoreUnknownKeys`: il server può aggiungere campi senza rompere l'app
 *   già installata (Obtainium aggiorna quando vuole lui, non insieme al server).
 * - `explicitNulls = false`: i campi opzionali assenti non viaggiano come `null`.
 * - `encodeDefaults = true`: i default del contratto (es. `lang = "it"`) partono
 *   davvero, invece di affidarsi al default del server.
 * - `coerceInputValues`: un `null` dove ci aspettiamo un default non fa fallire
 *   la decodifica di tutta la risposta.
 */
val BrainJson: Json = Json {
    ignoreUnknownKeys = true
    explicitNulls = false
    encodeDefaults = true
    coerceInputValues = true
    isLenient = true
}

/**
 * Identificativi che il backend manda a volte come numero (Monica, Vikunja) e a
 * volte come stringa (mem0, UID CalDAV). Nell'app sono sempre stringhe.
 */
object LenientIdSerializer : KSerializer<String> {
    override val descriptor: SerialDescriptor =
        PrimitiveSerialDescriptor("io.github.enricof64.eri.LenientId", PrimitiveKind.STRING)

    override fun serialize(encoder: Encoder, value: String) = encoder.encodeString(value)

    override fun deserialize(decoder: Decoder): String {
        val jd = decoder as? JsonDecoder ?: return decoder.decodeString()
        return when (val el = jd.decodeJsonElement()) {
            is JsonPrimitive -> el.contentOrNull.orEmpty()
            else -> el.toString()
        }
    }
}

/**
 * Le risposte-lista del backend non hanno una forma sola: a volte un array
 * nudo, a volte `{results: [...]}`, `{events: [...]}`, `{items: [...]}`.
 * Questa funzione accetta tutte e torna l'array, o un array vuoto.
 */
fun extractList(element: JsonElement?, vararg preferredKeys: String): JsonArray {
    return when (element) {
        null, JsonNull -> JsonArray(emptyList())
        is JsonArray -> element
        is JsonObject -> {
            val keys = preferredKeys.toList() + listOf("results", "items", "data")
            keys.firstNotNullOfOrNull { element[it] as? JsonArray } ?: JsonArray(emptyList())
        }
        else -> JsonArray(emptyList())
    }
}
