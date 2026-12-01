// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

// Regole comuni del Device Agent (P2 «Mani»): rischio, errori strutturati,
// campi modificabili nella scheda di conferma. Niente Android qui.

/** Quando chiedere conferma (SPEC §1.3 `device_action`, §1.6). */
object RiskPolicy {
    /**
     * Il rischio dichiarato dall'app vince se è più alto di quello del server;
     * uno strumento sconosciuto all'app vale «alto». [always] (SMS, chiamate)
     * chiede conferma qualunque sia la soglia dell'utente.
     */
    fun needsConfirmation(local: Risk?, server: Risk, threshold: Risk, always: Boolean = false): Boolean {
        if (always) return true
        val l = local ?: Risk.HIGH
        val effective = if (l.atLeast(server)) l else server
        return effective.atLeast(threshold)
    }
}

/**
 * Permessi che uno strumento può chiedere. [key] è stabile: finisce nel testo
 * d'errore che legge il modello e nel chip «Consenti» della UI.
 */
enum class DevicePermission(val key: String, val label: String) {
    CONTACTS("contacts", "Contatti"),
    SMS("sms", "SMS"),
    PHONE("phone", "Telefono"),
    CALENDAR("calendar", "Calendario"),
    /** SPEC §40: «only while using the app», precise or approximate. */
    LOCATION("location", "Posizione"),
    /** Accesso alle notifiche: interruttore speciale nelle impostazioni, non un dialog. */
    NOTIFICATIONS("notification_listener", "Accesso alle notifiche"),
    /** Accesso a «Non disturbare»: anche questo solo dalle impostazioni. */
    DND("dnd_access", "Accesso a Non disturbare");

    companion object {
        fun fromKey(key: String): DevicePermission? = entries.firstOrNull { it.key == key }
    }
}

/**
 * Errori strutturati degli strumenti. Il server passa al modello SOLO il campo
 * `error` (brain-assist/orchestrator.py, `resume_turn`), quindi il testo deve
 * bastare da solo: codice stabile in testa, poi la spiegazione in italiano.
 * Formato: `codice[dettaglio]: messaggio` oppure `codice: messaggio`.
 */
object DeviceErrors {
    const val PERMISSION_REQUIRED = "permission_required"
    const val AMBIGUOUS = "ambiguous"
    const val NOT_FOUND = "not_found"
    const val INVALID_ARGS = "invalid_args"
    const val UNAVAILABLE = "unavailable"

    fun result(code: String, message: String, detail: String? = null, extra: JsonObject? = null): DeviceToolResult {
        val head = if (detail != null) "$code[$detail]" else code
        val json = buildJsonObject {
            put("code", code)
            detail?.let { put("detail", it) }
            put("message", message)
            extra?.forEach { (k, v) -> put(k, v) }
        }
        return DeviceToolResult(false, json, "$head: $message")
    }

    fun permissionRequired(p: DevicePermission): DeviceToolResult = result(
        PERMISSION_REQUIRED,
        "manca il permesso «${p.label}». Di' all'utente di toccare «Consenti» sotto la risposta e poi di riprovare.",
        p.key,
    )

    fun invalid(message: String) = result(INVALID_ARGS, message)

    /** Il codice in testa a un errore (`permission_required[sms]: …` → `permission_required`). */
    fun code(error: String?): String? {
        if (error.isNullOrBlank()) return null
        val m = HEAD.find(error) ?: return null
        return m.groupValues[1]
    }

    /** Il permesso mancante, se l'errore è un `permission_required[…]`. */
    fun missingPermission(error: String?): DevicePermission? {
        if (error.isNullOrBlank()) return null
        val m = HEAD.find(error) ?: return null
        if (m.groupValues[1] != PERMISSION_REQUIRED) return null
        return DevicePermission.fromKey(m.groupValues[2])
    }

    private val HEAD = Regex("^([a-z_]+)(?:\\[([a-z_]+)])?:")
}

/**
 * Argomenti che l'utente può correggere nella scheda di conferma (oggi il
 * testo dell'SMS). La UI mostra un campo di testo per questi, il resto è fisso.
 */
object ConfirmEdits {
    private val EDITABLE = mapOf("send_sms" to "text")

    fun editableArg(toolName: String): String? = EDITABLE[toolName]

    fun editableValue(action: DeviceAction): String? {
        val key = editableArg(action.name) ?: return null
        return (action.args[key] as? JsonPrimitive)?.content
    }

    /** Gli argomenti con il valore corretto dall'utente (vuoto = non si cambia nulla). */
    fun withEdit(action: DeviceAction, value: String?): JsonObject {
        val key = editableArg(action.name) ?: return action.args
        if (value.isNullOrBlank()) return action.args
        return JsonObject(action.args + (key to JsonPrimitive(value)))
    }
}
