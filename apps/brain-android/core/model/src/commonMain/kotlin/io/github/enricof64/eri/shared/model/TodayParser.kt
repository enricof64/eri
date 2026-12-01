// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * Decodifica la risposta di `/v1/app/today` sezione per sezione.
 *
 * Una sezione rotta (dati inattesi o `{error}` dal server) diventa
 * `Section(error = ...)`: le altre si mostrano comunque. È la stessa scelta del
 * server, che fa fallire le sezioni in isolamento.
 */
object TodayParser {

    fun parse(root: JsonObject): Today = Today(
        date = (root["date"] as? JsonPrimitive)?.contentOrNull,
        userId = (root["user_id"] as? JsonPrimitive)?.contentOrNull,
        events = listSection(root["events"], CalendarEvent.serializer(), "events"),
        tasks = section(root["tasks"], TodayTasks.serializer()),
        birthdays = listSection(root["birthdays"], Birthday.serializer(), "birthdays"),
        reminders = listSection(root["reminders"], Reminder.serializer(), "reminders"),
        journal = section(root["journal"], JournalEntry.serializer()),
    )

    fun parse(text: String): Today = parse(BrainJson.parseToJsonElement(text) as JsonObject)

    private fun sectionError(el: JsonElement?): String? {
        val obj = el as? JsonObject ?: return null
        val err = obj["error"] ?: return null
        return when (err) {
            is JsonPrimitive -> err.contentOrNull ?: "errore"
            is JsonObject -> (err["message"] as? JsonPrimitive)?.contentOrNull ?: err.toString()
            else -> err.toString()
        }
    }

    private fun <T> section(el: JsonElement?, ser: KSerializer<T>): Section<T> {
        if (el == null || el == JsonNull) return Section(null)
        sectionError(el)?.let { return Section(null, it) }
        return runCatching { Section(BrainJson.decodeFromJsonElement(ser, el)) }
            .getOrElse { Section(null, "formato inatteso: ${it.message?.take(120)}") }
    }

    private fun <T> listSection(el: JsonElement?, ser: KSerializer<T>, key: String): Section<List<T>> {
        if (el == null || el == JsonNull) return Section(emptyList())
        if (el !is JsonArray) sectionError(el)?.let { return Section(null, it) }
        val arr = extractList(el, key)
        return runCatching { Section(BrainJson.decodeFromJsonElement(ListSerializer(ser), arr)) }
            .getOrElse { Section(null, "formato inatteso: ${it.message?.take(120)}") }
    }
}
