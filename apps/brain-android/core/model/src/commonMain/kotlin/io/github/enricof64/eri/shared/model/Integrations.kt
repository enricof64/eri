// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull

enum class IntegrationState(val wire: String) {
    CONNECTED("connected"),
    NEEDS_ACTION("needs_action"),
    OFF("off"),
    PROVIDED_BY_SERVER("provided_by_server"),
    UNAVAILABLE("unavailable");

    companion object {
        fun of(s: String?): IntegrationState =
            entries.firstOrNull { it.wire == s } ?: OFF
    }
}

data class Integration(
    val id: String,
    val name: String,
    val kind: String,
    val state: IntegrationState,
    val reason: String,
    val message: String,
    val route: String,
    val webPath: String?,
    val providedBy: String,
    val verified: Boolean,
    val checkedAt: String?,
    val note: String?,
    /** The MCP template a native integration covers (`github`, `home-assistant`…); null = none. */
    val template: String? = null,
    /** Card contract (additive on the server): the stable code to translate; empty on an older server, then [reason] is the code. */
    val reasonCode: String = "",
    /** When it was last seen working (ISO), or null when the server does not know. */
    val lastOkAt: String? = null,
    /** What the person can do about it: `reconnect`, `retry`, `configure` (ids only; the destination is [webPath]). */
    val actions: List<String> = emptyList(),
) {
    /** The code a client translates: the new field, else the old one. */
    val code: String get() = reasonCode.ifEmpty { reason }

    /** The card offers a way to link it again (an expired consent, a rejected token, a broken link). */
    val canReconnect: Boolean get() = "reconnect" in actions
}

data class Integrations(
    val version: Int,
    val webBase: String?,
    val items: List<Integration>,
    val errors: List<String>,
)

private val KNOWN_ACTIONS = setOf("reconnect", "retry", "configure")

object IntegrationsParser {
    fun parse(root: JsonObject): Integrations {
        val version = (root["version"] as? JsonPrimitive)?.contentOrNull?.toIntOrNull() ?: 1
        val webBase = root.str("web_base")?.takeIf { it.startsWith("https://") }?.trimEnd('/')
        val items = mutableListOf<Integration>()
        val errors = mutableListOf<String>()

        (root["items"] as? JsonArray)?.forEach { el ->
            val o = el as? JsonObject ?: return@forEach
            val id = o.str("id") ?: return@forEach
            val name = o.str("name") ?: id
            val kind = o.str("kind") ?: ""
            val state = IntegrationState.of(o.str("state"))
            val reason = o.str("reason") ?: ""
            val message = o.str("message") ?: ""
            val configAt = o["configure_at"] as? JsonObject
            val route = configAt?.str("route") ?: ""
            val webPath = configAt?.str("web")?.takeIf { it.startsWith("/") }
            val providedBy = o.str("provided_by") ?: ""
            val verified = (o["verified"] as? JsonPrimitive)?.booleanOrNull ?: false
            val checkedAt = o.str("checked_at")
            val note = o.str("note")
            val template = o.str("template")?.takeIf { it.isNotBlank() }
            val reasonCode = o.str("reason_code") ?: ""
            val lastOkAt = o.str("last_ok_at")?.takeIf { it.isNotBlank() }
            val actions = (o["actions"] as? JsonArray)?.mapNotNull { a ->
                (a as? JsonObject)?.str("id")?.takeIf { it in KNOWN_ACTIONS }
            }.orEmpty()

            items += Integration(
                id = id,
                name = name,
                kind = kind,
                state = state,
                reason = reason,
                message = message,
                route = route,
                webPath = webPath,
                providedBy = providedBy,
                verified = verified,
                checkedAt = checkedAt,
                note = note,
                template = template,
                reasonCode = reasonCode,
                lastOkAt = lastOkAt,
                actions = actions,
            )
        }

        (root["errors"] as? JsonArray)?.forEach { el ->
            val e = (el as? JsonPrimitive)?.contentOrNull
            if (e != null) errors += e
        }

        return Integrations(version, webBase, items, errors)
    }
}

object IntegrationsUi {
    /** Italian label of the state. */
    fun stateLabel(s: IntegrationState): String = when (s) {
        IntegrationState.CONNECTED -> "Collegato"
        IntegrationState.NEEDS_ACTION -> "Da sistemare"
        IntegrationState.OFF -> "Spento"
        IntegrationState.PROVIDED_BY_SERVER -> "Fornito dal server"
        IntegrationState.UNAVAILABLE -> "Non disponibile su questo server"
    }

    /** «Configurato in …» place for a route; null for unknown routes. */
    fun placeLabel(route: String): String? = when (route) {
        "settings.links" -> "Impostazioni › Collegamenti"
        "settings.connectors" -> "Impostazioni › Servizi"
        "settings.models" -> "Impostazioni › Modelli"
        "settings.tools" -> "Studio › Strumenti"
        "settings.github_app" -> "Impostazioni › Collegamenti"
        "settings.spaces" -> "Impostazioni › Spazi"
        "server.env" -> "ambiente del server"
        else -> null
    }

    /** Absolute https link to the web page, or null (no web base, server.env, no path). */
    fun webLink(webBase: String?, it: Integration): String? =
        if (webBase == null || it.webPath == null || !webBase.startsWith("https://")) null
        else webBase.trimEnd('/') + it.webPath

    /**
     * Groups for the screen, in this order, empty groups dropped:
     * "Account personali" = kind personal; "Servizi del server" = kind server or space;
     * "Strumenti per agenti" = kind tool_server; "Conti bancari" = kind bank; "Funzioni del server" = kind addon.
     */
    fun groups(items: List<Integration>): List<Pair<String, List<Integration>>> {
        val groups = mutableListOf<Pair<String, List<Integration>>>()

        val personal = items.filter { it.kind == "personal" }
        if (personal.isNotEmpty()) groups += "Account personali" to personal

        val server = items.filter { it.kind == "server" || it.kind == "space" }
        if (server.isNotEmpty()) groups += "Servizi del server" to server

        val toolServer = items.filter { it.kind == "tool_server" }
        if (toolServer.isNotEmpty()) groups += "Strumenti per agenti" to toolServer

        val bank = items.filter { it.kind == "bank" }
        if (bank.isNotEmpty()) groups += "Conti bancari" to bank

        val addon = items.filter { it.kind == "addon" }
        if (addon.isNotEmpty()) groups += "Funzioni del server" to addon

        return groups
    }

    /** Studio path with optional focus and space: `/?studio=tab&focus=key` or `/?space=id&studio=tab&focus=key`. */
    fun studioPath(tab: String, focus: String? = null, spaceId: String? = null): String {
        val encoded = StringBuilder()
        if (spaceId != null) {
            encoded.append("space=").append(enc(spaceId)).append("&")
        }
        encoded.append("studio=").append(enc(tab))
        if (!focus.isNullOrEmpty()) {
            encoded.append("&focus=").append(enc(focus))
        }
        return "/?" + encoded.toString()
    }

    /** Settings path with optional space: `/?settings=section` or `/?space=id&settings=section`. */
    fun settingsPath(section: String, spaceId: String? = null): String {
        val encoded = StringBuilder()
        if (spaceId != null) {
            encoded.append("space=").append(enc(spaceId)).append("&")
        }
        encoded.append("settings=").append(enc(section))
        return "/?" + encoded.toString()
    }

    /** Absolute https link to a relative path, or null (no web base or non-https). */
    fun link(webBase: String?, path: String): String? {
        if (webBase == null || !webBase.startsWith("https://") || !path.startsWith("/")) return null
        return webBase.trimEnd('/') + path
    }

    /** Count of connected/provided integrations and count needing action. */
    fun summary(items: List<Integration>): Pair<Int, Int> {
        val connected = items.count { it.state == IntegrationState.CONNECTED || it.state == IntegrationState.PROVIDED_BY_SERVER }
        val needsAction = items.count { it.state == IntegrationState.NEEDS_ACTION }
        return connected to needsAction
    }

    private const val HEX = "0123456789ABCDEF"

    private fun enc(s: String): String {
        val bytes = s.encodeToByteArray()
        val result = StringBuilder()
        for (b in bytes) {
            val c = b.toInt() and 0xFF
            when (c) {
                in 48..57, in 65..90, in 97..122, 45, 46, 95, 126 -> result.append(c.toChar())
                else -> result.append('%').append(HEX[c shr 4]).append(HEX[c and 0xF])
            }
        }
        return result.toString()
    }
}
