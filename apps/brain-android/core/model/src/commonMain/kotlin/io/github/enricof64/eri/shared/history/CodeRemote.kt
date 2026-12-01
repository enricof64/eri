// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put

/** `GET /v1/code/cli/remote/config` (SPEC §580, §771): off unless the server says so. */
@Serializable
data class RemoteConfig(
    val enabled: Boolean = false,
    /** This client may drive a machine (the owner's app or browser login). */
    @SerialName("can_drive") val canDrive: Boolean = false,
    @SerialName("web_sender") val webSender: Boolean = false,
    @SerialName("q_ttl_s") val qTtlS: Int = 45,
)

/** One machine of `GET /v1/code/cli/remote/machines`. */
@Serializable
data class RemoteMachine(
    val id: String = "",
    val name: String = "",
    val armed: Boolean = false,
    val revoked: Boolean = false,
    val online: Boolean = false,
    /** The live session (a mirrored session id), empty when none. */
    val session: String = "",
    /** `running` | `idle` | `waiting` | `offline`. */
    val state: String = "offline",
    val mode: String = "",
    /** A machine on the old protocol only reads: no Stop, no modes, no approvals. */
    @SerialName("read_only") val readOnly: Boolean = true,
    @SerialName("last_seen") val lastSeen: Double? = null,
)

@Serializable
data class RemoteMachineList(val results: List<RemoteMachine> = emptyList())

/** An approval request of the machine (`GET …/machines/{id}/requests`, and the `request` frame of the stream). */
@Serializable
data class RemoteRequest(
    val id: String = "",
    /** `command` | `write` | `edit` | `web` | `tool`. */
    val kind: String = "command",
    val command: String = "",
    val cwd: String = "",
    /** `open` | `allowed` | `denied` | `expired`. */
    val status: String = "open",
    val ts: Double = 0.0,
    val expires: Double = 0.0,
    @SerialName("expires_in") val expiresIn: Int = 0,
)

@Serializable
data class RemoteRequestList(val results: List<RemoteRequest> = emptyList())

@Serializable
data class RemoteSent(val id: String = "", val status: String = "")

/** One frame of `GET /v1/code/cli/sessions/{id}/stream`. */
sealed interface RemoteFrame {
    data class Mirror(val event: CodeCliEvent) : RemoteFrame
    data class State(val state: String, val mode: String, val machine: String, val online: Boolean, val canDrive: Boolean) : RemoteFrame
    data class Request(val request: RemoteRequest) : RemoteFrame
    data class Ack(val id: String, val kind: String, val status: String) : RemoteFrame
}

/** What the screen offers for a mirrored session (the same words as the web's `remoteView`). */
enum class RemoteView { OFF, NOT_ENABLED, OFFLINE, NOT_LIVE, WATCH_ONLY, READ_ONLY, READY }

/**
 * The pure rules of driving a QuERI session from the phone (SPEC §771): what to show, the closed message bodies, the stream
 * frames, the mode names, the approval card. The same code on Android, iOS and desktop.
 */
object CodeRemote {
    /** ERI Code's four modes, in the order of its picker; the names the server takes. */
    val MODES = listOf("classic", "plan", "semi_auto", "full_auto")

    /** Semi-auto and Full-auto are confirmed first, as in ERI Code (the server insists on `auto_confirmed`). */
    fun needsConfirm(mode: String): Boolean = mode == "semi_auto" || mode == "full_auto"

    fun stateOf(s: String?): String = if (s in setOf("running", "idle", "waiting", "offline")) s!! else "offline"

    /** The machine that runs [sessionId] (its live session), or null. */
    fun machineFor(machines: List<RemoteMachine>, sessionId: String): RemoteMachine? =
        machines.firstOrNull { it.session == sessionId }

    fun view(conf: RemoteConfig?, machines: List<RemoteMachine>, sessionId: String, name: String? = null): Pair<RemoteView, RemoteMachine?> {
        if (conf == null || !conf.enabled) return RemoteView.OFF to null
        val m = machineFor(machines, sessionId)
            ?: machines.firstOrNull { it.session.isEmpty() && !name.isNullOrBlank() && it.name == name }
            ?: return RemoteView.OFF to null
        return when {
            m.revoked || !m.armed -> RemoteView.NOT_ENABLED
            !m.online -> RemoteView.OFFLINE
            m.session != sessionId -> RemoteView.NOT_LIVE
            !conf.canDrive -> RemoteView.WATCH_ONLY
            m.readOnly -> RemoteView.READ_ONLY
            else -> RemoteView.READY
        } to m
    }

    // ── the closed message bodies (no command, path or tool field exists) ─────────

    fun promptBody(session: String, text: String, nonce: String): JsonObject =
        buildJsonObject { put("kind", "prompt"); put("session", session); put("text", text); put("nonce", nonce) }

    fun interruptBody(session: String, nonce: String): JsonObject =
        buildJsonObject { put("kind", "interrupt"); put("session", session); put("nonce", nonce) }

    /** Semi-auto and Full-auto carry the confirmation the person gave on this phone. */
    fun modeBody(session: String, mode: String, nonce: String): JsonObject = buildJsonObject {
        put("kind", "mode"); put("session", session); put("mode", mode); put("nonce", nonce)
        if (needsConfirm(mode)) put("auto_confirmed", true)
    }

    fun answerBody(session: String, requestId: String, allow: Boolean, remember: Boolean, nonce: String): JsonObject = buildJsonObject {
        put("kind", "answer"); put("session", session); put("request_id", requestId)
        put("decision", if (allow) "allow" else "deny"); put("nonce", nonce)
        if (allow && remember) put("remember", true)
    }

    /** An idempotency key: 8..40 safe characters, fresh per send. */
    fun nonce(random: () -> Long, nowMillis: Long): String =
        ("n" + nowMillis.toString(36) + random().toString(36) + random().toString(36)).filter { it.isLetterOrDigit() }.take(40).padEnd(8, '0')

    // ── the stream ───────────────────────────────────────────────────────────────

    /** One frame (`event:` name and `data:` text); anything unknown or malformed is dropped, never a crash. */
    fun parseFrame(event: String?, data: String): RemoteFrame? {
        val o = runCatching { BrainJson.parseToJsonElement(data).jsonObject }.getOrNull() ?: return null
        fun str(k: String) = (o[k] as? JsonPrimitive)?.contentOrNull
        return when (event) {
            "mirror" -> runCatching { BrainJson.decodeFromJsonElement(CodeCliEvent.serializer(), o) }.getOrNull()
                ?.takeIf { it.kind.isNotEmpty() }?.let(RemoteFrame::Mirror)
            "state" -> RemoteFrame.State(
                stateOf(str("state")), str("mode")?.takeIf { it in MODES }.orEmpty(), str("machine").orEmpty(),
                (o["online"] as? JsonPrimitive)?.booleanOrNull == true, (o["can_drive"] as? JsonPrimitive)?.booleanOrNull == true,
            )
            "request" -> runCatching { BrainJson.decodeFromJsonElement(RemoteRequest.serializer(), o) }.getOrNull()
                ?.takeIf { it.id.isNotEmpty() }?.let(RemoteFrame::Request)
            "ack" -> str("id")?.let { RemoteFrame.Ack(it, str("kind").orEmpty(), str("status").orEmpty()) }
            else -> null
        }
    }

    /** Open requests after [frame]: a request that is no longer `open` leaves the list. */
    fun applyRequest(open: List<RemoteRequest>, r: RemoteRequest): List<RemoteRequest> {
        val rest = open.filterNot { it.id == r.id }
        return if (r.status == "open") rest + r else rest
    }

    /** The requests still answerable: `open` and not past the time the server gave (client clock, [receivedAt] + expiresIn). */
    fun answerable(r: RemoteRequest, receivedAtMillis: Long, nowMillis: Long): Boolean =
        r.status == "open" && nowMillis - receivedAtMillis < r.expiresIn * 1000L

    /**
     * The request as the approval card ERI Code already has (title, the command as parameters, a countdown): so the phone shows
     * the same card, with «Yes for this session» as the second approval.
     */
    fun toCard(r: RemoteRequest, receivedAtMillis: Long, title: String, rememberLabel: String): ApprovalCard = ApprovalCard(
        id = r.id, kind = "cli", title = title, text = title, paramsText = r.command.take(1000), status = "pending",
        expires = (receivedAtMillis + r.expiresIn * 1000L) / 1000.0, canApprove = true, remember = rememberLabel,
        nonce = "0".repeat(32), // the card insists on a nonce; this answer has none (the machine checks «still open and not expired»)
    )
}
