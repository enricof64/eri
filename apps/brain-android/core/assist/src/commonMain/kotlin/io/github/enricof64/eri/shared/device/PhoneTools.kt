// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

import io.github.enricof64.eri.shared.model.DeviceToolSpec
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonObjectBuilder
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject

/**
 * Le definizioni degli strumenti del telefono di P2 «Mani» (SPEC §1.6), qui e
 * non in androidApp per due motivi:
 *  1. il server manda TUTTI gli strumenti a ogni turno e la cache del prompt
 *     regge solo se il blocco è identico byte per byte: niente orari, niente
 *     elenchi costruiti da una mappa, sempre lo stesso ordine ([ORDER]);
 *  2. così i test controllano ordine, rischi e peso del blocco senza Android.
 *
 * Nomi canonici del SPEC (§1.6), gli stessi delle regole del router server.
 * Descrizioni corte: ogni parola qui si paga in token a ogni turno.
 */
data class ToolDef(val name: String, val description: String, val risk: Risk, val parameters: JsonObject, val alwaysConfirm: Boolean = false) {
    fun spec() = DeviceToolSpec(name, description, parameters, risk)
}

/** Base per gli strumenti che prendono nome, descrizione e schema da un [ToolDef]. */
abstract class DefinedTool(val def: ToolDef) : DeviceTool {
    override val name: String get() = def.name
    override val description: String get() = def.description
    override val parameters: JsonObject get() = def.parameters
    override val risk: Risk get() = def.risk
    override val alwaysConfirm: Boolean get() = def.alwaysConfirm
}

private fun schema(required: List<String>, props: JsonObjectBuilder.() -> Unit): JsonObject = buildJsonObject {
    put("type", "object")
    putJsonObject("properties", props)
    if (required.isNotEmpty()) putJsonArray("required") { required.forEach { add(it) } }
}

private fun JsonObjectBuilder.str(name: String, description: String? = null) =
    putJsonObject(name) { put("type", "string"); description?.let { put("description", it) } }

private fun JsonObjectBuilder.enumOf(name: String, values: List<String>) =
    putJsonObject(name) { put("type", "string"); putJsonArray("enum") { values.forEach { add(it) } } }

object PhoneTools {
    const val ISO = "ISO-8601; senza fuso = Europe/Paris"
    /** SPEC §189.31: the channels of `call.via` (the values of the server's `phone_contact_channels`). */
    val CALL_VIA = listOf("cell", "whatsapp", "whatsapp_business", "whatsapp_clone")

    val CONTACTS_SEARCH = ToolDef(
        "contacts_search",
        "Cerca nella rubrica del telefono: numeri, email, compleanno. Non serve per call/send_sms.",
        Risk.LOW,
        schema(listOf("query")) { str("query", "Nome o numero") },
    )
    val SEND_SMS = ToolDef(
        "send_sms",
        "Invia un SMS (l'utente conferma). Dai il nome: con più numeri il telefono sceglie e lo dice. Di' «scrivo», mai «chiamo»; mai un SMS al posto di una chiamata.",
        Risk.HIGH,
        schema(listOf("to", "text")) { str("to", "Nome in rubrica o numero"); str("text") },
        alwaysConfirm = true,
    )
    val CALL = ToolDef(
        "call",
        "Telefona (l'utente conferma). Dai il nome: con più numeri il telefono sceglie e lo dice. Se non riesci a chiamare, dillo: mai un SMS al suo posto. via solo se l'utente nomina il canale.",
        Risk.HIGH,
        schema(listOf("to")) {
            str("to", "Nome in rubrica o numero")
            enumOf("via", CALL_VIA)
        },
        alwaysConfirm = true,
    )
    val CALENDAR_EVENTS = ToolDef(
        "calendar_events", "Eventi del calendario del telefono in un intervallo (default: prossime 24 ore).", Risk.LOW,
        schema(emptyList()) { str("from", ISO); str("to", ISO) },
    )
    val CALENDAR_CREATE = ToolDef(
        "calendar_create", "Aggiunge un evento al calendario del telefono.", Risk.MEDIUM,
        schema(listOf("title", "start")) {
            str("title"); str("start", ISO); str("end", "Default: start + 1 h"); str("location"); str("notes")
        },
    )
    val NAVIGATE = ToolDef(
        "navigate",
        "Navigation (Waze if installed). Takes a person too: the phone finds the address, never ask for it.",
        Risk.LOW,
        schema(listOf("destination")) {
            str("destination", "Address, place, «casa», a person («da mamma»)")
            str("which", "Reply to «which one?»")
            enumOf("app", listOf("waze", "maps"))
            putJsonObject("lat") { put("type", "number") }
            putJsonObject("lon") { put("type", "number") }
        },
    )
    val MEDIA_CONTROL = ToolDef(
        "media_control", "Comanda la musica/il media in riproduzione.", Risk.LOW,
        schema(listOf("action")) { enumOf("action", listOf("play", "pause", "toggle", "next", "previous")) },
    )
    val SET_VOLUME = ToolDef(
        "set_volume", "Volume: livello 0-100 oppure delta in punti.", Risk.LOW,
        schema(emptyList()) {
            enumOf("stream", listOf("media", "ring", "notification", "alarm", "call"))
            putJsonObject("level") { put("type", "integer"); put("minimum", 0); put("maximum", 100) }
            putJsonObject("delta") { put("type", "integer"); put("minimum", -100); put("maximum", 100) }
        },
    )
    val DND = ToolDef(
        "dnd", "Attiva o disattiva Non disturbare.", Risk.LOW,
        schema(listOf("on")) { putJsonObject("on") { put("type", "boolean") }; str("until", ISO) },
    )
    val FLASHLIGHT = ToolDef(
        "flashlight", "Accende o spegne la torcia.", Risk.LOW,
        schema(listOf("on")) { putJsonObject("on") { put("type", "boolean") } },
    )
    val READ_NOTIFICATIONS = ToolDef(
        "read_notifications", "Legge le notifiche recenti.", Risk.MEDIUM,
        schema(emptyList()) {
            str("app", "Filtra per app")
            putJsonObject("limit") { put("type", "integer"); put("minimum", 1); put("maximum", 30) }
        },
    )

    /**
     * SPEC §40: the phone's position. The server never offers it to the model
     * (it asks for it itself, for weather / nearby_places / location), so it
     * is not in [ORDER] and costs no prompt: apps append it after everything.
     */
    val CURRENT_LOCATION = ToolDef(
        "current_location", "Posizione attuale del telefono (la chiede solo il server).", Risk.LOW,
        schema(emptyList()) { putJsonObject("coarse") { put("type", "boolean"); put("description", "Solo ~1 km") } },
    )

    /**
     * Ordine fisso con cui l'app annuncia gli strumenti di P2, DOPO quelli di
     * P0 (set_timer, set_alarm, open_app). Cambiarlo invalida la cache del
     * prompt del server: si aggiunge in coda.
     */
    val ORDER: List<ToolDef> = listOf(
        CONTACTS_SEARCH, SEND_SMS, CALL, CALENDAR_EVENTS, CALENDAR_CREATE, NAVIGATE,
        MEDIA_CONTROL, SET_VOLUME, DND, FLASHLIGHT, READ_NOTIFICATIONS,
    )
}
