// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** A reminder: at a moment ([at], ISO with offset) or [beforeMin] minutes before the due time. */
@Serializable
data class Reminder(
    val at: String? = null,
    @SerialName("before_min") val beforeMin: Int? = null,
)

/**
 * What a task IS, without where it lives or its sync state: the unit the
 * merge works on (SPEC §36.2). Dates are strings: `YYYY-MM-DD` for a day,
 * ISO with offset for a time.
 */
@Serializable
data class TaskFields(
    val title: String,
    val notes: String = "",
    val done: Boolean = false,
    @SerialName("completed_at") val completedAt: String? = null,
    val due: String? = null,
    val start: String? = null,
    /** 0 none, 1 low, 2 medium, 3 high. */
    val priority: Int = 0,
    val labels: List<String> = emptyList(),
    @SerialName("parent_uid") val parentUid: String? = null,
    val rrule: String? = null,
    val reminders: List<Reminder> = emptyList(),
    val position: Long? = null,
    /** Shared lists (§36.9): who it is assigned to (a Second Brain user id); editable. */
    @SerialName("assigned_to") val assignedTo: String? = null,
    /**
     * The shared project this task belongs to (a `brain_projects.id`, `X-ERI-PROJECT` on the server). Only an attribute:
     * the task stays in its list and personal; the server checks the person may see the project.
     */
    @SerialName("project_id") val projectId: String? = null,
    /** Who created / completed it: set by the server, never sent. */
    @SerialName("created_by") val createdBy: String? = null,
    @SerialName("completed_by") val completedBy: String? = null,
    /**
     * Added / completed in ANOTHER app (Nextcloud web, Tasks.org, Apple Reminders) by somebody
     * the server could not tell (§36.9.1): «da un'altra app». Set by the server, never sent.
     */
    @SerialName("created_ext") val createdExt: Boolean = false,
    @SerialName("completed_ext") val completedExt: Boolean = false,
)

/** A task as `/v1/tasks` returns it. */
@Serializable
data class RemoteTask(
    val id: String,
    @SerialName("list_id") val listId: String,
    val uid: String = "",
    val ref: String = "",
    val title: String,
    val notes: String = "",
    val done: Boolean = false,
    @SerialName("completed_at") val completedAt: String? = null,
    val due: String? = null,
    val start: String? = null,
    val priority: Int = 0,
    val labels: List<String> = emptyList(),
    @SerialName("parent_uid") val parentUid: String? = null,
    val rrule: String? = null,
    val reminders: List<Reminder> = emptyList(),
    val position: Long? = null,
    val etag: String? = null,
    val modified: String? = null,
    @SerialName("assigned_to") val assignedTo: String? = null,
    @SerialName("project_id") val projectId: String? = null,
    @SerialName("created_by") val createdBy: String? = null,
    @SerialName("completed_by") val completedBy: String? = null,
    @SerialName("created_ext") val createdExt: Boolean = false,
    @SerialName("completed_ext") val completedExt: Boolean = false,
) {
    val fields: TaskFields
        get() = TaskFields(title, notes, done, completedAt, due, start, priority, labels, parentUid, rrule, reminders, position,
            assignedTo, projectId, createdBy, completedBy, createdExt, completedExt)
}

/** A person of a shared list (§36.9); [userId] null = an account of the task server that is nobody here. */
@Serializable
data class Member(
    @SerialName("user_id") val userId: String? = null,
    @SerialName("display_name") val displayName: String = "",
    val initials: String = "",
    val owner: Boolean = false,
    val write: Boolean = false,
    /** Shared with them, applied when they link their Nextcloud. */
    val pending: Boolean = false,
)

@Serializable
data class RemoteList(
    val id: String,
    val name: String,
    val color: String? = null,
    val ctag: String? = null,
    val readonly: Boolean = false,
    val shared: Boolean = false,
    val owner: String? = null,
    @SerialName("shared_out") val sharedOut: Boolean = false,
    /** The same shared list in every member's app. */
    val key: String? = null,
    val members: List<Member> = emptyList(),
    /** MY notifications for this shared list (opt-in). */
    val notify: Boolean = false,
)

@Serializable
data class SyncResponse(
    val lists: List<RemoteList> = emptyList(),
    val changed: Map<String, List<RemoteTask>> = emptyMap(),
    @SerialName("default_list_id") val defaultListId: String? = null,
    val backend: String? = null,
    val errors: Map<String, String> = emptyMap(),
    /** The profile's own user id: «me» for assignment and attribution. */
    @SerialName("user_id") val userId: String? = null,
)

@Serializable
data class Capabilities(
    val sharing: Boolean = false,
    val subtasks: Boolean = true,
    val recurrence: Boolean = true,
    val reminders: Boolean = true,
    val labels: Boolean = true,
    val positions: Boolean = true,
)

@Serializable
data class TasksStatus(
    val configured: Boolean = false,
    val backend: String? = null,
    val reason: String? = null,
    val capabilities: Capabilities? = null,
)

@Serializable
data class ShareRow(val principal: String, val display: String = "", val write: Boolean = false, @SerialName("user_id") val userId: String? = null)

@Serializable
data class Person(
    @SerialName("user_id") val userId: String,
    @SerialName("display_name") val displayName: String = "",
    val shareable: Boolean = false,
    /** Has a task store on the same server (false = a share waits until they link Nextcloud). */
    val linked: Boolean = false,
    val initials: String = "",
)

@Serializable
data class PendingShare(@SerialName("user_id") val userId: String, val write: Boolean = true)

@Serializable
data class Shares(val shares: List<ShareRow> = emptyList(), val people: List<Person> = emptyList(),
                  val pending: List<PendingShare> = emptyList())

@Serializable
data class Me(@SerialName("user_id") val userId: String, @SerialName("is_admin") val isAdmin: Boolean = false,
              @SerialName("can_share") val canShare: Boolean = false)

/** `GET /v1/tasks/people`: who a list can be shared with. */
@Serializable
data class People(val me: Me, val people: List<Person> = emptyList())

@Serializable
data class MemberStatus(@SerialName("user_id") val userId: String, val status: String)

/** `POST /v1/tasks/shared-lists`. */
@Serializable
data class SharedListCreated(val list: CreatedList? = null, val members: List<MemberStatus> = emptyList())

/** The list just made: [id] only when it is in MY store (an admin creating it for somebody else gets name and key). */
@Serializable
data class CreatedList(val id: String? = null, val name: String = "", val key: String? = null)

/** `POST /v1/tasks/parse`: what the server's model understood. */
@Serializable
data class ParsedRemote(
    val title: String,
    val due: String? = null,
    val list: String? = null,
    val labels: List<String> = emptyList(),
    val priority: Int = 0,
    val rrule: String? = null,
    val reminders: List<Reminder> = emptyList(),
)

/**
 * A task on the phone. The local database is the source of truth for the UI:
 * every edit lands here first ([dirty]) and the sync engine reconciles it.
 */
@Serializable
data class LocalTask(
    /** Stable on the phone (a UUID), also before the server knows the task. */
    val localId: String,
    /** The list the user put it in. */
    val listId: String,
    /** iCalendar UID: made on the phone, so subtasks can point at a task created offline. */
    val uid: String,
    val fields: TaskFields,
    /** The server's id inside [remoteListId]; null until created there. */
    val remoteId: String? = null,
    /** Where the server copy lives (differs from [listId] after a move not pushed yet). */
    val remoteListId: String? = null,
    /** ETag of the server version [base] came from (`If-Match` of the next push). */
    val etag: String? = null,
    /** The last server version seen: the common ancestor of a three-way merge. */
    val base: TaskFields? = null,
    val dirty: Boolean = false,
    /** Deleted on the phone: kept as a tombstone until the server delete succeeds. */
    val deleted: Boolean = false,
    /** Local edit counter: a push only marks the task clean if nobody edited meanwhile. */
    val rev: Long = 0,
    /** Last change on the phone or the server, epoch ms (orders the push queue). */
    val modified: Long = 0,
    /** The short handle the server and ERI use («[a1b2c3]»), once synced. */
    val ref: String? = null,
)

@Serializable
data class LocalList(
    val id: String,
    val name: String,
    val color: String? = null,
    /** ctag of the last pull of this list (null = pull it). */
    val ctag: String? = null,
    val readonly: Boolean = false,
    val shared: Boolean = false,
    val owner: String? = null,
    val sharedOut: Boolean = false,
    val key: String? = null,
    val members: List<Member> = emptyList(),
    val notify: Boolean = false,
) {
    /** Shared with somebody, or by somebody: members, attribution and assignment apply. */
    val isShared: Boolean get() = (shared || sharedOut) && members.size > 1

    /** Display name of a member, «null» if unknown. */
    fun nameOf(userId: String?): String? = members.firstOrNull { it.userId != null && it.userId == userId }?.displayName
}

/** One task of ERI's day plan (`POST /v1/tasks/plan`, SPEC §44), in the order ERI chose. */
@Serializable
data class PlanItem(
    val ref: String = "",
    val id: String = "",
    @SerialName("list_id") val listId: String = "",
    val title: String = "",
    val list: String = "",
    val due: String? = null,
    val priority: Int = 0,
    @SerialName("overdue_days") val overdueDays: Int = 0,
    /** When to do it today, «HH:MM» (ERI's suggestion, or the task's own time). */
    val at: String? = null,
    val note: String = "",
)

/** «Piano di oggi»: [text] (2–3 sentences) and the ordered [items]; [source] `llm` or `rules`. */
@Serializable
data class DayPlan(
    val date: String = "",
    val text: String = "",
    val items: List<PlanItem> = emptyList(),
    val overdue: Int = 0,
    val today: Int = 0,
    val events: Int = 0,
    val source: String = "",
    val style: String = "",
)

/** «Spezza in passi» (`POST /v1/tasks/breakdown`): the steps ERI proposes. */
@Serializable
data class Breakdown(val steps: List<String> = emptyList(), val style: String = "")
