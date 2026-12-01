// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.work

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put

/**
 * «Mappe» of a work project in ERI Chat and ERI Brain (SPEC §181, §185, §188.5): the same
 * server API as the web's tab — `GET …/maps` (state), `POST …/maps/generate` («Genera /
 * Aggiorna» with the person's model and language), `GET …/maps/floorplan/view` (the map
 * as a self-contained page, shown in a locked WebView) and `PUT …/maps/settings` (the
 * project's «solo locale» override, owners and admins of the space), `PUT …/maps/auto` (the
 * automatic refresh, code permission) and the month's spend on the project's budget
 * (SPEC §181.16). Parsing is pure and unit-tested.
 */
data class MapsView(
    /** none | active | ready | failed | unavailable (the web's `mapsState`). */
    val phase: String,
    val state: String = "",
    val position: Int? = null,
    val calls: Int? = null,
    val commit: String = "",
    /** Unix seconds of the map, null = unknown. */
    val generatedAt: Long? = null,
    /** Commits of the default branch since the map, null = unknown. */
    val behind: Int? = null,
    val model: String = "",
    val language: String = "",
    val error: String = "",
    val reason: String = "",
    /** generate | update | null (no permission, or a job is running). */
    val action: String? = null,
    val hasMap: Boolean = false,
    val history: List<MapsEntry> = emptyList(),
    val choices: MapsChoices = MapsChoices(),
    /** Owner or admin of the space: may change [localOnly]. */
    val canManage: Boolean = false,
    /** The project's override: never a cloud model, whoever generates (`initial_model: local`). */
    val localOnly: Boolean = false,
    /** The automatic refresh (SPEC §181.15) and whether the person may change it (§181.16). */
    val auto: MapsAuto = MapsAuto(),
    val canAuto: Boolean = false,
    /** Why the map's cloud run went local (`meta.cloud_fallback`, "" = it did not). */
    val fallback: String = "",
    val budget: MapsBudget = MapsBudget(),
    /** P4 (SPEC §181.17): Archify's diagrams, newest first, and the current/last diagram job. */
    val diagrams: List<MapsDiagram> = emptyList(),
    val diagramJob: DiagramJob = DiagramJob(),
    /** The person may draw (code permission) and no diagram job runs. */
    val canDraw: Boolean = false,
    /** The project's last model choice for diagrams (local | cloud). */
    val diagramModel: String = "local",
    /** The project keeps as many diagrams as it may. */
    val diagramsFull: Boolean = false,
) {
    val stale: Boolean get() = (behind ?: 0) > 0
    val active: Boolean get() = phase == "active"
}

/** An earlier map (the server keeps a short history). */
data class MapsEntry(val commit: String, val generatedAt: Long?, val model: String, val language: String)

data class MapsChoices(
    val cloudAvailable: Boolean = false,
    /** no_key | policy, when the cloud model is not available. */
    val cloudReason: String = "no_key",
    val cloudLabel: String = "",
    val defaultModel: String = "local",
    val languages: List<String> = CodeMaps.LANGUAGES,
    /** The project's last language ("" = none yet). */
    val language: String = "",
)

/** One Archify diagram (the web's `diagramsState().list`). */
data class MapsDiagram(
    val slug: String,
    val title: String,
    /** One of [CodeMaps.DIAGRAM_TYPES], or "" when unknown. */
    val type: String = "",
    val commit: String = "",
    val generatedAt: Long? = null,
    val model: String = "",
    val question: String = "",
    /** Why its cloud run went local ("" = it did not). */
    val fallback: String = "",
)

/** The current or last diagram job: phase active | failed | done | "". */
data class DiagramJob(
    val phase: String = "",
    val state: String = "",
    val position: Int? = null,
    val calls: Int? = null,
    val checking: Boolean = false,
    val question: String = "",
    val error: String = "",
)

/** The automatic refresh as the tab shows it (the web's `mapsAutoView`). */
data class MapsAuto(
    val enabled: Boolean = false,
    /** local | cloud */
    val model: String = "local",
    val by: String = "",
    /** Unix seconds of the next run, null = none scheduled. */
    val dueAt: Long? = null,
    /** merge | weekly | first | "" */
    val last: String = "",
    val error: String = "",
)

/** SPEC §181.16: what the maps cost the project this month (the web's `mapsBudgetView`). */
data class MapsBudget(
    val tokens: Long = 0,
    val runs: Int = 0,
    val seconds: Double = 0.0,
    /** Paid models only, else null. */
    val amount: Double? = null,
    val currency: String = "",
    /** budget.project_over | budget.project_paused | "" */
    val blocked: String = "",
) {
    val show: Boolean get() = runs > 0 || blocked.isNotEmpty()
    val paused: Boolean get() = blocked == "budget.project_paused"
}

/** The person's pick for the next run. */
data class MapsPick(val model: String, val language: String)

object CodeMaps {
    val ACTIVE = listOf("queued", "waiting", "running")
    val LANGUAGES = listOf("it", "en", "fr", "es", "de")

    fun parse(d: JsonObject): MapsView {
        val st = d.obj("status")
        val meta = d.obj("meta")
        val state = st?.str("state").orEmpty()
        val active = state in ACTIVE
        val failed = state == "failed"
        val phase = when {
            active -> "active"
            meta != null -> "ready"
            failed -> "failed"
            d.bool("available") == false -> "unavailable"
            else -> "none"
        }
        val canGenerate = d.bool("can_generate") == true
        return MapsView(
            phase = phase,
            state = state,
            position = st?.int("position")?.takeIf { active },
            calls = st?.obj("progress")?.int("llm_calls")?.takeIf { active },
            commit = meta?.str("commit").orEmpty().take(7),
            generatedAt = meta?.time("generated_at"),
            behind = d.int("behind"),
            model = meta?.str("model").orEmpty(),
            language = meta?.str("language").orEmpty().takeIf { it in LANGUAGES }.orEmpty(),
            error = if (failed) st?.str("error")?.ifBlank { null } ?: "error" else "",
            reason = d.str("reason").orEmpty(),
            action = if (canGenerate && !active) (if (meta != null) "update" else "generate") else null,
            hasMap = meta != null,
            history = (d["history"] as? JsonArray).orEmpty().mapNotNull { it as? JsonObject }.map { h ->
                MapsEntry(h.str("commit").orEmpty().take(7), h.time("generated_at"), h.str("model").orEmpty(),
                    h.str("language").orEmpty())
            },
            choices = parseChoices(d.obj("choices")),
            canManage = d.bool("can_manage") == true,
            localOnly = d.obj("settings")?.str("initial_model") == "local",
            auto = parseAuto(d.obj("auto")),
            canAuto = d.bool("can_auto") == true,
            fallback = meta?.str("cloud_fallback").orEmpty(),
            budget = parseBudget(d.obj("budget")),
            diagrams = parseDiagrams(d["diagrams"] as? JsonArray),
            diagramJob = parseDiagramJob(d.obj("diagram_status")),
            canDraw = d.bool("can_draw") == true && d.obj("diagram_status")?.str("state") !in ACTIVE,
            diagramModel = if (d.str("diagram_model") == "cloud") "cloud" else "local",
            diagramsFull = d.int("diagrams_max")?.let { it > 0 && parseDiagrams(d["diagrams"] as? JsonArray).size >= it } == true,
        )
    }

    val DIAGRAM_TYPES = listOf("architecture", "workflow", "sequence", "dataflow", "lifecycle", "erd", "class", "tree",
        "timeline", "waterfall")

    fun parseDiagrams(a: JsonArray?): List<MapsDiagram> = a.orEmpty().mapNotNull { it as? JsonObject }.mapNotNull { m ->
        val slug = m.str("slug")?.ifBlank { null } ?: return@mapNotNull null
        MapsDiagram(
            slug = slug,
            title = m.str("title")?.ifBlank { null } ?: m.str("question")?.ifBlank { null } ?: slug,
            type = m.str("type").orEmpty().takeIf { it in DIAGRAM_TYPES }.orEmpty(),
            commit = m.str("commit").orEmpty().take(7),
            generatedAt = m.time("generated_at"),
            model = m.str("model").orEmpty(),
            question = m.str("question").orEmpty(),
            fallback = m.str("cloud_fallback").orEmpty(),
        )
    }

    fun parseDiagramJob(st: JsonObject?): DiagramJob {
        if (st == null) return DiagramJob()
        val state = st.str("state").orEmpty()
        val phase = when (state) {
            in ACTIVE -> "active"
            "failed" -> "failed"
            "done" -> "done"
            else -> ""
        }
        val active = phase == "active"
        return DiagramJob(
            phase = phase,
            state = state,
            position = st.int("position")?.takeIf { active },
            calls = st.obj("progress")?.int("llm_calls")?.takeIf { active },
            checking = active && st.bool("checking") == true,
            question = st.str("question").orEmpty(),
            error = if (phase == "failed") st.str("error")?.ifBlank { null } ?: "error" else "",
        )
    }

    /** The body of «Nuovo diagramma» (the web's `diagramBody`). */
    fun diagramBody(question: String, type: String, pick: MapsPick): JsonObject = buildJsonObject {
        put("question", question.trim())
        if (type in DIAGRAM_TYPES) put("type", type)
        put("model", if (pick.model == "cloud") "cloud" else "local")
        if (pick.language in LANGUAGES) put("language", pick.language)
    }

    fun parseAuto(a: JsonObject?): MapsAuto {
        if (a == null) return MapsAuto()
        val st = a.obj("state")
        val last = st?.str("last_reason").orEmpty().removePrefix("auto:")
        return MapsAuto(
            enabled = a.bool("enabled") == true,
            model = if (a.str("model") == "cloud") "cloud" else "local",
            by = a.str("by").orEmpty(),
            dueAt = st?.prim("due_at")?.takeIf { !it.isString }?.doubleOrNull?.takeIf { it > 0 }?.toLong(),
            last = last.takeIf { it in listOf("merge", "weekly", "first") }.orEmpty(),
            error = st?.str("error").orEmpty(),
        )
    }

    fun parseBudget(b: JsonObject?): MapsBudget {
        if (b == null) return MapsBudget()
        fun num(k: String) = b.prim(k)?.takeIf { !it.isString }?.doubleOrNull?.takeIf { it > 0 } ?: 0.0
        val amount = num("amount")
        val currency = b.str("currency").orEmpty()
        val blocked = b.str("cloud_blocked").orEmpty()
        return MapsBudget(
            tokens = num("tokens").toLong(),
            runs = num("runs").toInt(),
            seconds = num("seconds"),
            amount = amount.takeIf { it > 0 && currency.isNotEmpty() },
            currency = if (amount > 0) currency else "",
            blocked = blocked.takeIf { it == "budget.project_over" || it == "budget.project_paused" }.orEmpty(),
        )
    }

    /** The body of `PUT …/maps/auto` (the web's `mapsAutoBody`): cloud only when asked. */
    fun autoBody(enabled: Boolean, cloud: Boolean = false): JsonObject = buildJsonObject {
        put("auto", enabled)
        if (enabled) put("model", if (cloud) "cloud" else "local")
    }

    /** The body of the «solo locale» switch. */
    fun settingsBody(localOnly: Boolean): JsonObject = buildJsonObject { put("initial_model", if (localOnly) "local" else "auto") }

    fun parseChoices(c: JsonObject?): MapsChoices {
        if (c == null) return MapsChoices()
        val cloud = (c["models"] as? JsonArray).orEmpty().mapNotNull { it as? JsonObject }.firstOrNull { it.str("id") == "cloud" }
        val langs = (c["languages"] as? JsonArray).orEmpty().mapNotNull { (it as? JsonPrimitive)?.contentOrNullSafe() }
            .filter { it in LANGUAGES }.ifEmpty { LANGUAGES }
        val available = cloud?.bool("available") == true
        return MapsChoices(
            cloudAvailable = available,
            cloudReason = if (available) "" else cloud?.str("reason")?.ifBlank { null } ?: "no_key",
            cloudLabel = cloud?.str("label").orEmpty(),
            defaultModel = c.str("default_model") ?: "local",
            languages = langs,
            language = c.str("language").orEmpty(),
        )
    }

    /**
     * The pick shown (the web's `mapsChoice`): model = picked, else the server's default,
     * cloud only while available; language = picked, else the project's last, else the UI
     * language when offered, else the first.
     */
    fun pick(c: MapsChoices, uiLang: String, picked: MapsPick? = null): MapsPick {
        val want = picked?.model?.ifBlank { null } ?: c.defaultModel
        val model = if (want == "cloud" && c.cloudAvailable) "cloud" else "local"
        val ui = uiLang.take(2).lowercase()
        val language = listOfNotNull(picked?.language, c.language, ui).firstOrNull { it in c.languages }
            ?: c.languages.firstOrNull() ?: "it"
        return MapsPick(model, language)
    }

    /** The body of «Genera / Aggiorna». */
    fun generateBody(p: MapsPick, tool: String = "floorplan"): JsonObject = buildJsonObject {
        put("tool", tool)
        put("model", if (p.model == "cloud") "cloud" else "local")
        if (p.language in LANGUAGES) put("language", p.language)
    }

    private fun JsonObject.obj(k: String) = this[k] as? JsonObject
    private fun JsonObject.prim(k: String) = this[k] as? JsonPrimitive
    private fun JsonObject.str(k: String): String? = prim(k)?.takeIf { it.isString }?.content
    private fun JsonObject.bool(k: String): Boolean? = prim(k)?.booleanOrNull
    private fun JsonObject.int(k: String): Int? = prim(k)?.takeIf { !it.isString }?.intOrNull

    /** `generated_at`: unix seconds, or an ISO-8601 string (seconds then). */
    private fun JsonObject.time(k: String): Long? {
        val p = prim(k) ?: return null
        if (!p.isString) return p.longOrNull ?: p.content.toDoubleOrNull()?.toLong()
        return runCatching { java.time.OffsetDateTime.parse(p.content).toEpochSecond() }.getOrNull()
            ?: runCatching { java.time.Instant.parse(p.content).epochSecond }.getOrNull()
    }

    private fun JsonPrimitive.contentOrNullSafe(): String? = if (isString) content else null

    private fun JsonArray?.orEmpty(): List<JsonElement> = this ?: emptyList()

    /** Maps exist only in work spaces (the web: «solo negli spazi di lavoro»). */
    fun available(spaceId: String?): Boolean = SpaceRules.isWorkId(spaceId)
}

/** Client of the maps routes for ONE work space (the space header too, as WorkApi does). */
class CodeMapsApi(serverUrl: String, private val token: String, private val http: HttpClient, private val spaceId: String) {
    private val baseUrl = normalizeServerUrl(serverUrl)
    private fun p(pid: String) = "$baseUrl/v1/app/spaces/${spaceId.encodeURLPathPart()}/projects/${pid.encodeURLPathPart()}/maps"
    private fun HttpRequestBuilder.auth() { bearerAuth(token); header(SpaceRules.HEADER, spaceId) }

    suspend fun state(projectId: String): MapsView =
        CodeMaps.parse(decode(call { http.get(p(projectId)) { auth() } }))

    /** The map page (self-contained HTML: inline script, no network). */
    suspend fun viewHtml(projectId: String): String = call { http.get("${p(projectId)}/floorplan/view") { auth() } }.bodyAsText()

    /** The project's «solo locale» override (owner or admin of the space, 403 otherwise). */
    suspend fun setLocalOnly(projectId: String, localOnly: Boolean) {
        call {
            http.put("${p(projectId)}/settings") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(CodeMaps.settingsBody(localOnly).toString())
            }
        }
    }

    /** One diagram's standalone page (inline script, no network), for the locked WebView. */
    suspend fun diagramHtml(projectId: String, slug: String): String =
        call { http.get("${p(projectId)}/archify/${slug.encodeURLPathPart()}/view") { auth() } }.bodyAsText()

    /** «Nuovo diagramma»: one Archify diagram, queued (code permission, the person's own client). */
    suspend fun newDiagram(projectId: String, question: String, type: String, pick: MapsPick) {
        call {
            http.post("${p(projectId)}/archify") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(CodeMaps.diagramBody(question, type, pick).toString())
            }
        }
    }

    suspend fun deleteDiagram(projectId: String, slug: String) {
        call { http.delete("${p(projectId)}/archify/${slug.encodeURLPathPart()}") { auth() } }
    }

    /** The automatic refresh on/off (code permission on the project, the person's own client). */
    suspend fun setAuto(projectId: String, enabled: Boolean, cloud: Boolean = false) {
        call {
            http.put("${p(projectId)}/auto") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(CodeMaps.autoBody(enabled, cloud).toString())
            }
        }
    }

    suspend fun generate(projectId: String, pick: MapsPick) {
        call {
            http.post("${p(projectId)}/generate") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(CodeMaps.generateBody(pick).toString())
            }
        }
    }

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (!resp.status.isSuccess()) {
            val text = runCatching { resp.bodyAsText() }.getOrDefault("")
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(resp.status.value, detail?.code ?: "http_${resp.status.value}",
                detail?.message ?: text.take(200).ifBlank { resp.status.description })
        }
        return resp
    }

    private suspend fun decode(resp: HttpResponse): JsonObject = try {
        BrainJson.parseToJsonElement(resp.bodyAsText()) as? JsonObject ?: JsonObject(emptyMap())
    } catch (e: Exception) {
        throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
    }
}
