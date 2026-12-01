// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.model.DeviceToolSpec
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject

/**
 * The phone's Clock timer for ERI Chat (SPEC §33): the only device tool this
 * app declares. When the assistant starts an in-chat timer, the server sends a
 * `set_timer` device action with the same label and length: the Clock app
 * rings (one alarm only), the card in the chat is just a view of it.
 *
 * Same contract as Second Brain's `SetTimerTool` (androidApp), so the server
 * sees the same tool from both apps.
 */
object PhoneTimer {
    const val NAME = "set_timer"
    const val MAX_SECONDS = 86400

    val SPEC = DeviceToolSpec(
        name = NAME,
        description = "Avvia un timer (conto alla rovescia) sul telefono.",
        parameters = buildJsonObject {
            put("type", "object")
            putJsonObject("properties") {
                putJsonObject("seconds") { put("type", "integer"); put("minimum", 1); put("maximum", MAX_SECONDS); put("description", "Durata in secondi") }
                putJsonObject("label") { put("type", "string"); put("description", "Etichetta del timer") }
            }
            putJsonArray("required") { add("seconds") }
        },
        risk = Risk.LOW,
    )

    /** The arguments of a `set_timer` action, or null if unusable. */
    fun parse(args: JsonObject): Pair<Int, String?>? {
        val seconds = runCatching { args["seconds"]?.jsonPrimitive?.intOrNull }.getOrNull() ?: return null
        if (seconds !in 1..MAX_SECONDS) return null
        val label = runCatching { args["label"]?.jsonPrimitive?.content }.getOrNull()?.trim()?.takeIf { it.isNotEmpty() }
        return seconds to label
    }

    /**
     * The server's own fields of the action (SPEC §33.4): which timer and its
     * end time, so an app in the background can start the Clock later for the
     * time LEFT. Null with an older server (then nothing can be deferred).
     */
    fun ref(args: JsonObject): TimerRef? = runCatching {
        val id = args["timer_id"]?.jsonPrimitive?.content?.takeIf { it.isNotBlank() } ?: return null
        val ends = args["ends_at"]?.jsonPrimitive?.doubleOrNull ?: return null
        val now = args["server_now"]?.jsonPrimitive?.doubleOrNull ?: return null
        TimerRef(id, ends, now)
    }.getOrNull()
}
