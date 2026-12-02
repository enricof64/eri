// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.data

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put

/** 412 `tasks.conflict`: the task changed on the server; [current] is that version (null = gone). */
class TaskConflictException(val current: RemoteTask?) :
    BrainApiException(412, "tasks.conflict", "the task changed on the server meanwhile")

/** What the check-in card shows: the question and where it stands (`scheduled`, `waiting`, `snoozed`, `answered`, `missed`...). */
@Serializable
data class CheckinInfo(val id: String = "", val text: String = "", val status: String = "", val answer: String? = null) {
    /** It still waits for an answer (a missed one may still be confirmed, like the notification buttons do). */
    val open: Boolean get() = status in setOf("scheduled", "waiting", "snoozed", "missed")
}

@Serializable
private data class ConflictBody(val task: RemoteTask? = null)

@Serializable
private data class TaskListBody(val tasks: List<RemoteTask> = emptyList())

/**
 * The person's tasks (SPEC §36.3) for ONE profile. The server proxies the
 * task store (CalDAV/Vikunja): the app knows only its host and token.
 */
class TasksApi(serverUrl: String, private val token: String, private val http: HttpClient) : ShoppingRemote {
    private val serverBase: String = normalizeServerUrl(serverUrl)
    val baseUrl: String = "$serverBase/v1/tasks"

    /** SPEC §792: one check-in of mine (the card a check-in notification opens). 404 for somebody else's. */
    suspend fun checkin(id: String): CheckinInfo =
        decode(call { http.get("$serverBase/v1/checkins/${seg(id)}") { auth() } }, CheckinInfo.serializer())

    /** SPEC §792: answers it (`yes`, `no`, `snooze`) from the card; the server returns the check-in as it is now. */
    suspend fun answerCheckin(id: String, answer: String): CheckinInfo = decode(call {
        http.post("$serverBase/v1/checkins/${seg(id)}/answer") { auth(); json(buildJsonObject { put("answer", answer) }) }
    }, CheckinInfo.serializer())

    suspend fun status(): TasksStatus = decode(call { http.get("$baseUrl/status") { auth() } }, TasksStatus.serializer())

    suspend fun sync(known: Map<String, String>): SyncResponse = decode(call {
        http.get("$baseUrl/sync") {
            auth()
            if (known.isNotEmpty()) parameter("known", known.entries.joinToString(",") { "${it.key}:${it.value}" })
        }
    }, SyncResponse.serializer())

    suspend fun create(listId: String?, uid: String, f: TaskFields): RemoteTask = decode(call {
        http.post(if (listId != null) "$baseUrl/lists/${seg(listId)}/tasks" else baseUrl) {
            auth()
            json(buildJsonObject { put("uid", uid); fieldsJson(f, ALL).forEach { (k, v) -> put(k, v) } })
        }
    }, RemoteTask.serializer())

    /** Partial update of [fields] only (a cleared value is sent as null). */
    suspend fun update(listId: String, id: String, f: TaskFields, fields: Set<String>, ifMatch: String?): RemoteTask = decode(call {
        http.patch("$baseUrl/lists/${seg(listId)}/tasks/${seg(id)}") {
            auth()
            ifMatch?.let { header(HttpHeaders.IfMatch, it) }
            json(fieldsJson(f, fields))
        }
    }, RemoteTask.serializer())

    suspend fun move(listId: String, id: String, toList: String, ifMatch: String?): RemoteTask = decode(call {
        http.post("$baseUrl/lists/${seg(listId)}/tasks/${seg(id)}/move") {
            auth()
            ifMatch?.let { header(HttpHeaders.IfMatch, it) }
            json(buildJsonObject { put("list_id", toList) })
        }
    }, RemoteTask.serializer())

    suspend fun delete(listId: String, id: String, ifMatch: String?) {
        call { http.delete("$baseUrl/lists/${seg(listId)}/tasks/${seg(id)}") { auth(); ifMatch?.let { header(HttpHeaders.IfMatch, it) } } }
    }

    suspend fun tasks(listId: String): List<RemoteTask> =
        decode(call { http.get("$baseUrl/lists/${seg(listId)}/tasks") { auth() } }, TaskListBody.serializer()).tasks

    suspend fun createList(name: String, color: String?): RemoteList = decode(call {
        http.post("$baseUrl/lists") { auth(); json(buildJsonObject { put("name", name); color?.let { put("color", it) } }) }
    }, RemoteList.serializer())

    suspend fun renameList(id: String, name: String?, color: String?): RemoteList = decode(call {
        http.patch("$baseUrl/lists/${seg(id)}") { auth(); json(buildJsonObject { name?.let { put("name", it) }; color?.let { put("color", it) } }) }
    }, RemoteList.serializer())

    /** Deletes a list and its tasks: only its owner (403 `tasks.not_owner` for a list shared with me). */
    suspend fun deleteList(id: String) {
        call { http.delete("$baseUrl/lists/${seg(id)}") { auth() } }
    }

    suspend fun shares(listId: String): Shares = decode(call { http.get("$baseUrl/lists/${seg(listId)}/shares") { auth() } }, Shares.serializer())

    /** [whenLinked]: somebody without Nextcloud yet gets it as soon as they link it (202, pending). */
    suspend fun share(listId: String, userId: String, write: Boolean, whenLinked: Boolean = false) {
        call {
            http.put("$baseUrl/lists/${seg(listId)}/shares/${seg(userId)}") {
                auth(); json(buildJsonObject { put("write", write); if (whenLinked) put("when_linked", true) })
            }
        }
    }

    /** The other people of this install, and whether I am an admin (§36.9). */
    suspend fun people(): People = decode(call { http.get("$baseUrl/people") { auth() } }, People.serializer())

    /** «Crea lista condivisa»: a list owned by [owner] (default me) shared with [members] in one step. */
    suspend fun createSharedList(name: String, members: List<String>, owner: String?, notify: Boolean,
                                 color: String? = null): SharedListCreated = decode(call {
        http.post("$baseUrl/shared-lists") {
            auth()
            json(buildJsonObject {
                put("name", name)
                put("members", JsonArray(members.map { JsonPrimitive(it) }))
                owner?.let { put("owner", it) }
                put("notify", notify)
                color?.let { put("color", it) }
            })
        }
    }, SharedListCreated.serializer())

    /**
     * `GET /v1/items`: the person's tasks and tickets in one list (SPEC items view). The app asks for the TICKETS only
     * ([type] `ticket`): its tasks are the local copy, which also works offline.
     */
    suspend fun items(type: String? = null, project: String? = null, status: String = "open"): ItemsResponse = decode(call {
        http.get("$serverBase/v1/items") {
            auth()
            type?.let { parameter("type", it) }
            project?.let { parameter("project", it) }
            parameter("status", status)
        }
    }, ItemsResponse.serializer())

    /** The projects a task can be assigned to, and which of them hold tickets. */
    suspend fun itemProjects(): ProjectChoices = decode(call { http.get("$serverBase/v1/items/projects") { auth() } }, ProjectChoices.serializer())

    /** MY notifications for a shared list. */
    /** «Lavoro: assegnati a me» (SPEC §71.2): read-only, asked when shown. */
    suspend fun work(): WorkTasks = decode(call { http.get("$baseUrl/work") { auth() } }, WorkTasks.serializer())

    /** «Progetti» (SPEC §778.5): the work projects the person can open as a board; empty unless the work list is on. */
    suspend fun workProjects(): WorkProjects = decode(call { http.get("$baseUrl/work/projects") { auth() } }, WorkProjects.serializer())

    // ── the project board (SPEC §778): the same gateway routes as ERI Work, as JSON text for :core:kanban ──
    private fun spacePath(spaceId: String) = "$serverBase/v1/app/spaces/${seg(spaceId)}"

    suspend fun boardJson(spaceId: String, projectId: String, since: String?, assignee: String?, query: String?): String = call {
        http.get("${spacePath(spaceId)}/projects/${seg(projectId)}/board") {
            auth()
            since?.let { parameter("since", it) }
            assignee?.let { parameter("assignee", it) }
            query?.takeIf { it.isNotBlank() }?.let { parameter("q", it) }
        }
    }.bodyAsText()

    suspend fun moveJson(spaceId: String, ref: String, status: String, before: String?, version: Int?): String = call {
        http.post("${spacePath(spaceId)}/tickets/${seg(ref)}/move") {
            auth()
            json(buildJsonObject {
                put("status", status)
                before?.let { put("before", it) }
                version?.let { put("version", it) }
            })
        }
    }.bodyAsText()

    suspend fun createCard(spaceId: String, projectId: String, title: String, status: String, idempotencyKey: String) {
        call {
            http.post("${spacePath(spaceId)}/projects/${seg(projectId)}/tickets") {
                auth(); header("Idempotency-Key", idempotencyKey)
                json(buildJsonObject { put("title", title); put("status", status) })
            }
        }
    }

    /** Turns the work list on or off for this person (opt-in, off by default). */
    suspend fun setWork(enabled: Boolean): WorkTasks = decode(call {
        http.put("$baseUrl/work/settings") { auth(); json(buildJsonObject { put("enabled", enabled) }) }
    }, WorkTasks.serializer())

    suspend fun setNotify(listId: String, enabled: Boolean) {
        call { http.put("$baseUrl/lists/${seg(listId)}/notify") { auth(); json(buildJsonObject { put("enabled", enabled) }) } }
    }

    suspend fun unshare(listId: String, userId: String) {
        call { http.delete("$baseUrl/lists/${seg(listId)}/shares/${seg(userId)}") { auth() } }
    }

    suspend fun parse(text: String, lang: String, now: String, lists: List<String>, labels: List<String>): ParsedRemote = decode(call {
        http.post("$baseUrl/parse") {
            auth()
            json(buildJsonObject {
                put("text", text); put("lang", lang); put("now", now)
                put("lists", JsonArray(lists.map { JsonPrimitive(it) }))
                put("labels", JsonArray(labels.map { JsonPrimitive(it) }))
            })
        }
    }, ParsedRemote.serializer())

    // ── ERI helps (§44) ─────────────────────────────────────────────────────
    /** «Piano di oggi»: today's and overdue tasks ordered around today's agenda. */
    suspend fun plan(now: String, lang: String): DayPlan = decode(call {
        http.post("$baseUrl/plan") { auth(); json(buildJsonObject { put("now", now); put("lang", lang) }) }
    }, DayPlan.serializer())

    /**
     * «Spezza in passi»: steps for a task of the store ([listId] + [taskId]) or, not synced
     * yet, for its [title]; the phone writes them as sub-tasks itself (offline first).
     */
    suspend fun breakdown(listId: String?, taskId: String?, title: String, notes: String, lang: String): Breakdown = decode(call {
        http.post("$baseUrl/breakdown") {
            auth()
            json(buildJsonObject {
                if (listId != null && taskId != null) { put("list_id", listId); put("task_id", taskId) }
                else { put("title", title); put("notes", notes) }
                put("lang", lang)
            })
        }
    }, Breakdown.serializer())

    // ── the Mealie shopping list (§36.10) ───────────────────────────────────
    override suspend fun shoppingStatus(): ShopStatus = decode(call { http.get("$baseUrl/shopping/status") { auth() } }, ShopStatus.serializer())

    override suspend fun shoppingLists(): ShopLists = decode(call { http.get("$baseUrl/shopping/lists") { auth() } }, ShopLists.serializer())

    override suspend fun shopping(listId: String?): ShopList = decode(call {
        http.get("$baseUrl/shopping") { auth(); listId?.let { parameter("list_id", it) } }
    }, ShopList.serializer())

    override suspend fun shoppingAdd(listId: String?, texts: List<String>): ShopList = decode(call {
        http.post("$baseUrl/shopping/items") {
            auth()
            json(buildJsonObject { listId?.let { put("list_id", it) }; put("texts", JsonArray(texts.map { JsonPrimitive(it) })) })
        }
    }, ShopList.serializer())

    override suspend fun shoppingCheck(listId: String, ids: List<String>, checked: Boolean): ShopList = decode(call {
        http.post("$baseUrl/shopping/check") {
            auth()
            json(buildJsonObject { put("list_id", listId); put("ids", JsonArray(ids.map { JsonPrimitive(it) })); put("checked", checked) })
        }
    }, ShopList.serializer())

    override suspend fun shoppingDelete(listId: String, ids: List<String>): ShopList = decode(call {
        http.post("$baseUrl/shopping/delete") {
            auth()
            json(buildJsonObject { put("list_id", listId); put("ids", JsonArray(ids.map { JsonPrimitive(it) })) })
        }
    }, ShopList.serializer())

    override suspend fun shoppingClearChecked(listId: String): ShopList = decode(call {
        http.post("$baseUrl/shopping/clear-checked") { auth(); json(buildJsonObject { put("list_id", listId) }) }
    }, ShopList.serializer())

    private fun seg(s: String) = s.encodeURLPathPart()

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private fun HttpRequestBuilder.json(body: JsonObject) {
        contentType(ContentType.Application.Json)
        setBody(body.toString())
    }

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (resp.status.isSuccess()) return resp
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        if (resp.status.value == 412) {
            throw TaskConflictException(runCatching { BrainJson.decodeFromString(ConflictBody.serializer(), text).task }.getOrNull())
        }
        val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
        throw BrainApiException(resp.status.value, detail?.code ?: "http_${resp.status.value}",
            detail?.message ?: text.take(200).ifBlank { resp.status.description })
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }

    companion object {
        val ALL = setOf("title", "notes", "done", "due", "start", "priority", "labels", "parent_uid", "rrule", "reminders", "position",
            "assigned_to", "project_id")

        /** The JSON of [f] restricted to [keys], with explicit nulls (a cleared due date must reach the server). */
        fun fieldsJson(f: TaskFields, keys: Set<String>): JsonObject {
            val all: Map<String, JsonElement> = mapOf(
                "title" to JsonPrimitive(f.title),
                "notes" to JsonPrimitive(f.notes),
                "done" to JsonPrimitive(f.done),
                "due" to (f.due?.let { JsonPrimitive(it) } ?: JsonNull),
                "start" to (f.start?.let { JsonPrimitive(it) } ?: JsonNull),
                "priority" to JsonPrimitive(f.priority),
                "labels" to JsonArray(f.labels.map { JsonPrimitive(it) }),
                "parent_uid" to (f.parentUid?.let { JsonPrimitive(it) } ?: JsonNull),
                "rrule" to (f.rrule?.let { JsonPrimitive(it) } ?: JsonNull),
                "reminders" to JsonArray(f.reminders.map { BrainJson.encodeToJsonElement(Reminder.serializer(), it).jsonObject }),
                "position" to (f.position?.let { JsonPrimitive(it) } ?: JsonNull),
                "assigned_to" to (f.assignedTo?.let { JsonPrimitive(it) } ?: JsonNull),
                "project_id" to (f.projectId?.let { JsonPrimitive(it) } ?: JsonNull),
            )
            return JsonObject(all.filterKeys { it in keys })
        }

        /** Which keys differ between [a] and [b] (API names). */
        fun changedKeys(a: TaskFields?, b: TaskFields): Set<String> {
            if (a == null) return ALL
            val out = HashSet<String>()
            if (a.title != b.title) out += "title"
            if (a.notes != b.notes) out += "notes"
            if (a.done != b.done) out += "done"
            if (a.due != b.due) out += "due"
            if (a.start != b.start) out += "start"
            if (a.priority != b.priority) out += "priority"
            if (a.labels != b.labels) out += "labels"
            if (a.parentUid != b.parentUid) out += "parent_uid"
            if (a.rrule != b.rrule) out += "rrule"
            if (a.reminders != b.reminders) out += "reminders"
            if (a.position != b.position) out += "position"
            if (a.assignedTo != b.assignedTo) out += "assigned_to"
            if (a.projectId != b.projectId) out += "project_id"
            return out
        }
    }
}
