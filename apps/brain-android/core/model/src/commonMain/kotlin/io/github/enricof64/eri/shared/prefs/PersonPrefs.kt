// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.prefs

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull

// SPEC brain-assist §188: the person's server settings the apps show and edit in parity
// with the web — notification channels (`/v1/app/notify/prefs`), proactive ERI
// (`/v1/proactive/prefs`, `/events`), «I miei modelli» (`/v1/models/paid`), «Accessi
// alle memorie» and «Collega l'app» (read-only, `/v1/app/memory-access`,
// `/v1/app/linked-apps`). The phone keeps the last answer (offline copy) and the edits
// not yet accepted (a pending patch, pushed later). Pure, unit-tested.

/** JSON helpers for the offline copy and the pending edits. */
object PrefsPatch {
    /**
     * [view] with [patch] applied the way the server applies a PUT of a subset: a field
     * replaces the old one, except an object inside an object (`categories`, `sources`),
     * which is merged one level deep (the server merges those too).
     */
    fun apply(view: JsonObject, patch: JsonObject): JsonObject {
        val out = view.toMutableMap()
        for ((k, v) in patch) {
            val old = out[k]
            out[k] = if (v is JsonObject && old is JsonObject) JsonObject(old + v) else v
        }
        return JsonObject(out)
    }

    /** Two pending patches as one (the later wins, nested objects merged). */
    fun merge(first: JsonObject?, later: JsonObject): JsonObject = if (first == null) later else apply(first, later)

    /** `{name: value}`, a one-field PUT. */
    fun field(name: String, value: Boolean) = JsonObject(mapOf(name to JsonPrimitive(value)))
    fun field(name: String, value: String) = JsonObject(mapOf(name to JsonPrimitive(value)))
}

internal fun JsonObject.prim(k: String) = this[k] as? JsonPrimitive
internal fun JsonObject.str(k: String): String? = prim(k)?.takeIf { it.isString }?.content
internal fun JsonObject.bool(k: String): Boolean? = prim(k)?.takeIf { !it.isString }?.booleanOrNull
internal fun JsonObject.int(k: String): Int? = prim(k)?.takeIf { !it.isString }?.intOrNull
internal fun JsonObject.obj(k: String): JsonObject? = this[k] as? JsonObject
internal fun JsonObject.arr(k: String): List<JsonElement> = (this[k] as? JsonArray) ?: emptyList()
internal fun JsonElement.asStr(): String? = (this as? JsonPrimitive)?.takeIf { it.isString }?.content

/** `GET /v1/app/notify/prefs`: which channel each kind of notification takes. */
data class NotifyPrefsView(
    /** category → `push` | `whatsapp` | `both`, in the server's order. */
    val categories: List<Pair<String, String>>,
    val channels: List<String>,
    val briefingEnabled: Boolean,
    val briefingTime: String,
    val pushAvailable: Boolean,
    val whatsappAvailable: Boolean,
    /** app (`brain`, `chat`, `notes`, `tasks`) → devices registered for it. */
    val pushApps: Map<String, Int>,
) {
    companion object {
        val CHANNELS = listOf("push", "whatsapp", "both")

        fun parse(d: JsonObject): NotifyPrefsView {
            val cats = d.obj("categories") ?: JsonObject(emptyMap())
            val defaults = d.obj("defaults") ?: JsonObject(emptyMap())
            val names = d.arr("category_names").mapNotNull { it.asStr() }.ifEmpty { cats.keys.toList() }
            val channels = d.arr("channels").mapNotNull { it.asStr() }.filter { it in CHANNELS }.ifEmpty { CHANNELS }
            val avail = d.obj("available")
            return NotifyPrefsView(
                categories = names.map { n -> n to (cats.str(n) ?: defaults.str(n) ?: "push").takeIf { it in channels }.orEmpty().ifEmpty { "push" } },
                channels = channels,
                briefingEnabled = d.bool("briefing_enabled") ?: true,
                briefingTime = d.str("briefing_time")?.takeIf { HHMM.matches(it) } ?: "08:30",
                pushAvailable = avail?.bool("push") ?: false,
                whatsappAvailable = avail?.bool("whatsapp") ?: false,
                pushApps = (d.obj("push_apps") ?: JsonObject(emptyMap())).mapNotNull { (k, v) ->
                    (v as? JsonPrimitive)?.intOrNull?.let { k to it }
                }.toMap(),
            )
        }

        fun channelPatch(category: String, channel: String): JsonObject =
            JsonObject(mapOf("categories" to JsonObject(mapOf(category to JsonPrimitive(channel)))))
    }
}

val HHMM = Regex("^([01]\\d|2[0-3]):[0-5]\\d$")

/** `HH:MM` of [hour] and [minute]. */
fun hhmm(hour: Int, minute: Int): String =
    "${hour.coerceIn(0, 23).toString().padStart(2, '0')}:${minute.coerceIn(0, 59).toString().padStart(2, '0')}"

/** `GET /v1/proactive/prefs`: the person's proactive ERI. */
data class ProactivePrefsView(
    val enabled: Boolean,
    /** source (`infra`, `mail`, `documents`, `calendar`) → on, in a fixed order. */
    val sources: List<Pair<String, Boolean>>,
    val digestEnabled: Boolean,
    val digestTime: String,
    val quietStart: String,
    val quietEnd: String,
    val budgetHour: Int,
    val budgetDay: Int,
    /** Lists edited on the web (VIP senders, blocked, keywords): only their size here. */
    val listSizes: Map<String, Int>,
    val serverEnabled: Boolean,
) {
    companion object {
        val SOURCES = listOf("infra", "mail", "documents", "calendar")
        val LISTS = listOf("vip_senders", "deny_senders", "important_keywords")

        fun parse(d: JsonObject): ProactivePrefsView {
            val src = d.obj("sources") ?: JsonObject(emptyMap())
            val infraOwner = d.bool("infra_owner") == true
            return ProactivePrefsView(
                enabled = d.bool("enabled") ?: true,
                // infra alerts are the install owner's only: the server ignores them for anyone else
                sources = SOURCES.filter { it != "infra" || infraOwner }.map { it to (src.bool(it) ?: false) },
                digestEnabled = d.bool("digest_enabled") ?: true,
                digestTime = d.str("digest_time")?.takeIf { HHMM.matches(it) } ?: "18:30",
                quietStart = d.str("quiet_start")?.takeIf { HHMM.matches(it) } ?: "22:30",
                quietEnd = d.str("quiet_end")?.takeIf { HHMM.matches(it) } ?: "07:30",
                budgetHour = d.int("budget_hour") ?: 0,
                budgetDay = d.int("budget_day") ?: 0,
                listSizes = LISTS.associateWith { d.arr(it).size },
                serverEnabled = d.bool("server_enabled") ?: true,
            )
        }

        fun source(name: String, on: Boolean) =
            JsonObject(mapOf("sources" to JsonObject(mapOf(name to JsonPrimitive(on)))))
    }
}

/** One entry of «Cosa ha fatto ERI oggi» (`GET /v1/proactive/events`). */
data class ProactiveEvent(
    val id: String,
    val source: String,
    val title: String,
    val status: String,
    val created: Long,
    val count: Int,
    /** `reply` | `reminder` | `fix` | null. */
    val actionKind: String?,
    /** `pending` | `accepted` | `dismissed` | `running` | null. */
    val actionState: String?,
    val actionSummary: String,
) {
    /** A proposal still waiting for the person. */
    val pending: Boolean get() = actionState == "pending"
    /** Accepted from the phone: a reminder only (a reply's draft is reviewed on the web, a fix from its approval). */
    val acceptHere: Boolean get() = pending && actionKind == "reminder"

    companion object {
        fun parseDay(d: JsonObject): List<ProactiveEvent> = d.arr("events").mapNotNull { e ->
            val o = e as? JsonObject ?: return@mapNotNull null
            val id = o.str("id") ?: return@mapNotNull null
            val a = o.obj("action")
            ProactiveEvent(
                id = id,
                source = o.str("source").orEmpty(),
                title = o.str("title").orEmpty(),
                status = o.str("status").orEmpty(),
                created = o.prim("created")?.takeIf { !it.isString }?.content?.toDoubleOrNull()?.toLong() ?: 0L,
                count = o.int("count") ?: 1,
                actionKind = a?.str("kind"),
                actionState = a?.str("state"),
                actionSummary = a?.str("summary") ?: a?.str("subject") ?: "",
            )
        }.sortedByDescending { it.created }
    }
}

/** A model of «I miei modelli» (`GET /v1/models/paid`). */
data class PaidModelRow(
    val id: String,
    val label: String,
    val provider: String,
    val enabled: Boolean,
    val synced: Boolean,
    val error: String,
) {
    companion object {
        fun parse(d: JsonObject): List<PaidModelRow> {
            val providers = d.arr("providers").mapNotNull { it as? JsonObject }
                .associate { (it.str("id") ?: "") to (it.str("label") ?: it.str("kind") ?: "") }
            return d.arr("models").mapNotNull { e ->
                val o = e as? JsonObject ?: return@mapNotNull null
                val id = o.str("id") ?: return@mapNotNull null
                PaidModelRow(
                    id = id,
                    label = o.str("label")?.ifBlank { null } ?: o.str("upstream") ?: id,
                    provider = providers[o.str("provider_id")].orEmpty(),
                    enabled = o.bool("enabled") ?: false,
                    synced = o.bool("synced") ?: true,
                    error = o.str("last_error").orEmpty(),
                )
            }
        }
    }
}

/** «Accessi alle memorie», what the person sees (`GET /v1/app/memory-access`). */
data class MemoryAccessView(
    val isAdmin: Boolean,
    /** My data (me and my agents' scopes) → who else can read it. */
    val mine: List<Pair<String, List<String>>>,
    /** What I can read → how (`self`, `owner`, `member`, `reader`, ``). */
    val canRead: List<Pair<String, String>>,
    /** Work spaces I reach as a member: name → role. */
    val spaces: List<Pair<String, String>>,
) {
    companion object {
        fun parse(d: JsonObject): MemoryAccessView {
            val me = d.str("user_id").orEmpty()
            val scopes = d.arr("scopes").mapNotNull { it as? JsonObject }
            val names = scopes.associate { (it.str("id") ?: "") to (it.str("display_name") ?: it.str("id") ?: "") }
            return MemoryAccessView(
                isAdmin = d.bool("is_admin") == true,
                mine = if (d.bool("is_admin") == true) emptyList() else scopes.map { s ->
                    (s.str("display_name") ?: s.str("id").orEmpty()) to
                        s.arr("readers").mapNotNull { it.asStr() }.filter { it != me && it != s.str("id") }
                },
                canRead = d.arr("can_read").mapNotNull { it as? JsonObject }.map { s ->
                    (s.str("display_name") ?: names[s.str("id")] ?: s.str("id").orEmpty()) to s.str("via").orEmpty()
                },
                spaces = d.arr("spaces").mapNotNull { it as? JsonObject }.map { s ->
                    (s.str("name") ?: s.str("space_id").orEmpty()) to s.str("role").orEmpty()
                },
            )
        }
    }
}

/** A phone linked to the account («Collega l'app», `GET /v1/app/linked-apps`). */
data class LinkedApp(val id: Long, val device: String, val expiresAt: String?) {
    companion object {
        fun parse(d: JsonObject): List<LinkedApp> = d.arr("apps").mapNotNull { e ->
            val o = e as? JsonObject ?: return@mapNotNull null
            val id = o.prim("id")?.longOrNull ?: return@mapNotNull null
            LinkedApp(id, o.str("device")?.ifBlank { null } ?: o.str("name").orEmpty(), o.str("expires_at")?.take(10))
        }
    }
}
