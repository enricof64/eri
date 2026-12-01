// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.phone

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.DeviceToolSpec
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject

/**
 * What the phone does when the server sends a `device_action` to ERI Chat (SPEC §33 timers, §40 location, §400 for iOS).
 * The platform implements it (iOS: local notifications and CoreLocation, in `:app-ios-chat`); a host with none passes null and
 * the chat declares no device tool, so the server never asks.
 */
interface ChatDeviceTools {
    /** What goes in `hello.device_tools` of the chat's own connection (never of a voice or queue transport: they do not answer). */
    val specs: List<DeviceToolSpec>

    /** Runs the action; never throws for an expected failure (permission, location off): that is an [DeviceOutcome] with `ok = false`. */
    suspend fun run(name: String, args: JsonObject): DeviceOutcome

    /** «Cancel» on a timer card: the platform stops what it scheduled for [timerId]. */
    fun cancelTimer(timerId: String) {}
}

/** The answer to one action: [ok] with a [result], or not ok with an [error] the server and the model read. */
class DeviceOutcome(
    val ok: Boolean,
    val result: JsonElement? = null,
    val error: String? = null,
    /** A sentence for the person, in their language, when only they can fix it (a denied permission); shown above the composer. */
    val notice: String? = null,
) {
    companion object {
        fun ok(result: JsonElement? = null) = DeviceOutcome(true, result)
        fun fail(error: String, result: JsonElement? = null, notice: String? = null) = DeviceOutcome(false, result, error, notice)
    }
}

/** The `set_timer` device tool: the same contract as ERI Chat for Android (`PhoneTimer`), so the server sees one tool. */
object PhoneTimerTool {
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

    /** What a `set_timer` asks: [seconds] 1..[MAX_SECONDS], an optional [label], and the server's [timerId] when it sent one (SPEC §33.4). */
    class Request(val seconds: Int, val label: String?, val timerId: String?)

    /** The arguments of a `set_timer` action, or null when they cannot be used. */
    fun parse(args: JsonObject): Request? {
        val seconds = runCatching { args["seconds"]?.jsonPrimitive?.intOrNull }.getOrNull() ?: return null
        if (seconds !in 1..MAX_SECONDS) return null
        val label = runCatching { args["label"]?.jsonPrimitive?.content }.getOrNull()?.trim()?.takeIf { it.isNotEmpty() }
        val id = runCatching { args["timer_id"]?.jsonPrimitive?.content }.getOrNull()?.takeIf { it.isNotBlank() }
        return Request(seconds, label, id)
    }
}

/** Turns a server `device_action` into the one `action_result` that answers it: every action is answered, so a turn never hangs. */
object DeviceActions {
    const val INVALID_ARGUMENTS = "invalid arguments"
    const val UNSUPPORTED = "this app does not do that"

    suspend fun answer(tools: ChatDeviceTools?, id: String, name: String, args: JsonObject, unsupported: String = UNSUPPORTED,
                       onNotice: (String) -> Unit = {}): ClientMessage.ActionResult {
        if (tools == null || tools.specs.none { it.name == name }) return ClientMessage.ActionResult(id, ok = false, error = unsupported)
        val outcome = try {
            tools.run(name, args)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            DeviceOutcome.fail(e.message?.takeIf { it.isNotBlank() } ?: "failed")
        }
        outcome.notice?.let(onNotice)
        return ClientMessage.ActionResult(id, ok = outcome.ok, result = outcome.result, error = outcome.error)
    }
}
