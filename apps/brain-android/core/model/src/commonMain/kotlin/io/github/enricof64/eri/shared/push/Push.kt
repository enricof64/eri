// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.push

import io.github.enricof64.eri.shared.model.ApprovalPush
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Il messaggio che il server manda via UnifiedPush (SPEC §4.A):
 * `{type, title, body, deep_link, turn_id?, notification_id?}`.
 * `notification_id` è l'id nell'archivio delle notifiche: toccando la
 * notifica l'app la segna come letta.
 */
@Serializable
data class PushMessage(
    val type: String = "system",
    val title: String = "",
    val body: String = "",
    @SerialName("deep_link") val deepLink: String? = null,
    @SerialName("turn_id") val turnId: String? = null,
    @SerialName("notification_id") val notificationId: String? = null,
    /**
     * Server hint on urgency: `info` | `warning` | `critical`. `warning` and
     * `critical` (infra alerts) go to the heads-up [PushChannel.ALERT].
     */
    @SerialName("priority_hint") val priorityHint: String? = null,
    /**
     * Richiesta di approvazione di un'azione sul server (`type` = `approval`)
     * o il suo esito (`approval_result`): id, nonce, verbo, argomento, scadenza.
     */
    val approval: ApprovalPush? = null,
    /**
     * What the lock screen may show (SPEC §769): `public` = the full text; absent = the apps keep the
     * text private until the phone is unlocked and show a generic line meanwhile.
     */
    val lock: String? = null,
    /** A check-in (SPEC §775): the quick answers a notification carries as buttons (`yes`, `snooze`, `no`). */
    val checkin: CheckinPush? = null,
    /** The assistant calls the person (`type` = `urgent_call`, docs/operate/urgent-call.md): the call's id, reason and expiry. */
    @SerialName("urgent_call") val urgentCall: UrgentCallPush? = null,
    /** The assistant phones the person's ERI Phone (`type` = `incoming_assistant_call`, SPEC 1006): `{call_id, expires_s, reason?}` or `{call_id, cancel: true}`. */
    @SerialName("incoming_assistant_call") val assistantCall: AssistantCallPush? = null,
) {
    /** The server allows the full text on the lock screen (never for a work space). */
    val fullOnLock: Boolean get() = lock == "public"

    /** Domanda con i tasti Approva/Nega (dati completi e ben formati). */
    val isApprovalRequest: Boolean get() = type == "approval" && approval?.actionable == true

    /** Esito di una richiesta: sostituisce la notifica della domanda. */
    val isApprovalResult: Boolean get() = type == "approval_result" && approval != null
    val channel: PushChannel get() = PushChannel.forMessage(type, priorityHint, deepLink)

    /**
     * Dove porta il tocco: il deep link del server; senza, la notifica stessa
     * nell'archivio (il testo nel cassetto è tagliato a 1000 caratteri); senza
     * nemmeno l'id, «Oggi».
     */
    val openLink: String
        get() = deepLink ?: notificationId?.let { "brain://notifications/$it" } ?: "brain://today"

    companion object {
        /**
         * Lettura tollerante: un corpo che non è il nostro JSON diventa una
         * notifica di sistema col testo così com'è, invece di sparire. Un corpo
         * vuoto → `null` (niente notifica vuota).
         */
        fun parse(text: String): PushMessage? {
            val s = text.trim()
            if (s.isEmpty()) return null
            if (s.startsWith("{")) {
                runCatching { BrainJson.decodeFromString(serializer(), s) }.getOrNull()?.let { m ->
                    if (m.title.isNotBlank() || m.body.isNotBlank()) {
                        return m.copy(
                            title = m.title.take(120),
                            body = m.body.take(1000),
                            deepLink = m.deepLink?.takeIf { it.startsWith("brain://") },
                            notificationId = m.notificationId?.take(64)?.takeIf { it.isNotBlank() },
                            checkin = m.checkin?.clean(),
                            urgentCall = m.urgentCall?.clean(),
                            assistantCall = m.assistantCall?.clean(),
                            approval = m.approval?.takeIf { io.github.enricof64.eri.shared.model.ApprovalLogic.validId(it.id) }
                                ?.let { a -> a.copy(openLink = a.openLink?.takeIf { it.startsWith("brain://") && it.length <= 200 }) },
                        )
                    }
                    return null
                }
            }
            return PushMessage(type = "system", title = "ERI Brain", body = s.take(1000))
        }
    }
}

/**
 * Corpo di `POST /v1/app/notifications/ack`: le notifiche che l'app ha ricevuto (SPEC §775).
 * [platform] (SPEC §792): `ios` | `desktop` | `web`; assente = `android` (le app Android non lo mandano: stessi byte di prima).
 */
@Serializable
data class NotificationAck(
    val ids: List<String>,
    val platform: String? = null,
    /** Epoch seconds the notification reached the device, when the client knows it (iOS: the notification's own date). */
    @SerialName("shown_at") val shownAt: Double? = null,
)

/** Corpo di `POST /v1/checkins/{id}/answer`. */
@Serializable
data class CheckinAnswer(val answer: String)

@Serializable
data class CheckinAction(val id: String = "", val label: String = "")

/** The data of a check-in notification: its id and the answers the server offers (SPEC §775). */
@Serializable
data class CheckinPush(val id: String = "", val actions: List<CheckinAction> = emptyList()) {
    /** Only a well-formed id and the three answers the server understands survive. */
    fun clean(): CheckinPush? {
        if (!ID.matches(id)) return null
        val ok = actions.filter { it.id in ANSWERS && it.label.isNotBlank() }.map { it.copy(label = it.label.take(40)) }.distinctBy { it.id }
        return if (ok.isEmpty()) null else copy(actions = ok.take(3))
    }

    companion object {
        val ANSWERS = setOf("yes", "no", "snooze")
        private val ID = Regex("^[A-Za-z0-9_-]{1,32}$")
    }
}

/** How loud a channel is; the Android app maps it to `NotificationManager.IMPORTANCE_*`. */
enum class ChannelImportance {
    /** Heads-up popup over other apps, sound/vibration per the user's settings. */
    HIGH,
    /** In the shade with sound, no popup. */
    DEFAULT,
}

/**
 * The Android notification channels.
 *
 * Android never lets an app RAISE the importance of a channel that already
 * exists (only the user can): the first app versions created some of them
 * silent, so the ids are versioned. A new version means a new channel; the
 * app deletes the [legacyIds] and carries over what the user had customised.
 */
enum class PushChannel(
    val id: String,
    val label: String,
    val description: String,
    val importance: ChannelImportance,
    val legacyIds: List<String>,
) {
    // v3 (2026-10-08): the v2 migration copied a LOWERED importance from the
    // old channels whenever the user had touched them, so on some phones the
    // "heads-up" channels stayed silent. v3 starts from the app's importance
    // again; see [ChannelMigration].
    ASSIST("assist_v3", "Assist", "Risposte di ERI, sessioni Code terminate e richieste di conferma",
        ChannelImportance.HIGH, listOf("assist", "assist_v2")),
    /** Richieste di ERI di agire sul server: compaiono in primo piano. */
    APPROVAL("approvazioni_v3", "Approvazioni", "ERI chiede il permesso di agire (Approva/Nega)",
        ChannelImportance.HIGH, listOf("approvazioni", "approvazioni_v2")),
    /** Allarmi dell'infrastruttura (priority_hint warning/critical). */
    ALERT("allarmi_v3", "Allarmi", "Allarmi del server e dell'infrastruttura",
        ChannelImportance.HIGH, listOf("allarmi_v2")),
    REMINDER("promemoria_v3", "Promemoria", "Promemoria e briefing",
        ChannelImportance.DEFAULT, listOf("promemoria", "promemoria_v2")),
    SYSTEM("sistema_v3", "Sistema", "Lavori programmati, riepiloghi e notifiche di prova",
        ChannelImportance.DEFAULT, listOf("sistema", "sistema_v2"));

    companion object {
        /** Ids of channels created by older app versions, to delete. */
        val legacy: Map<String, PushChannel> =
            entries.flatMap { ch -> ch.legacyIds.map { it to ch } }.toMap()

        fun forType(type: String): PushChannel = forMessage(type, null, null)

        /**
         * The channel of a server message. Order matters: an approval stays an
         * approval; an urgent hint wins over the type (an alert is sent as
         * `system`); a finished Code session or a chat answer is something the
         * user is waiting for, so it pops up even when sent as a `job`.
         */
        fun forMessage(type: String, priorityHint: String?, deepLink: String?): PushChannel {
            val t = type.lowercase()
            if (t == "approval" || t == "approval_result") return APPROVAL
            when (priorityHint?.lowercase()) {
                "warning", "critical" -> return ALERT
            }
            if (t == "alert") return ALERT
            if (t == "assist" || t == "confirm") return ASSIST
            val link = deepLink.orEmpty()
            if (link.startsWith("brain://code/") || link.startsWith("brain://chat/")) return ASSIST
            return when (t) {
                "reminder", "briefing" -> REMINDER
                else -> SYSTEM
            }
        }
    }
}

/**
 * Which app a push registration belongs to (SPEC §4.A.3): each app has its own
 * UnifiedPush endpoint, and the server sends a notification to the app it
 * belongs to (ERI Chat: chat answers, Code; Second Brain: the rest), falling
 * back to Second Brain.
 */
object PushApp {
    const val BRAIN = "brain"
    const val CHAT = "chat"
    const val NOTES = "notes"
    /** ERI Task: shared-list notifications (SPEC §36.9). */
    const val TASKS = "tasks"
    /** ERI Mail: the count-only «new mail» alert. */
    const val MAIL = "mail"
    /** ERI Phone: the assistant's incoming call (SPEC 1006); the server only rings registrations of this app. */
    const val PHONE = "phone"
    /** ERI Finance: budget, tax-deadline and sync alerts (a kind and a count, never a figure). */
    const val FINANCE = "finance"
}

/**
 * What a new channel takes over from an old one it replaces (pure, so it is
 * unit-tested). Android never lets an app raise a channel's importance again,
 * so a lowered importance must NOT be copied: only a channel the user BLOCKED
 * stays blocked; sound and vibration choices are kept.
 */
object ChannelMigration {
    /** `NotificationManager.IMPORTANCE_NONE`. */
    const val IMPORTANCE_NONE = 0

    data class Old(
        val importance: Int,
        val userSetImportance: Boolean,
        val userSetSound: Boolean,
        val vibrates: Boolean,
        val userSetVibration: Boolean,
    )

    data class Decision(
        /** null = keep the app's importance for the new channel. */
        val importance: Int?,
        val copySound: Boolean,
        /** null = keep the app's default (vibration on for HIGH channels). */
        val vibrate: Boolean?,
    )

    fun decide(old: Old): Decision = Decision(
        importance = if (old.userSetImportance && old.importance == IMPORTANCE_NONE) IMPORTANCE_NONE else null,
        copySound = old.userSetSound,
        vibrate = if (old.userSetVibration) old.vibrates else null,
    )

    /**
     * For the settings row: is the channel as loud as the app wants it?
     * `current` and `wanted` are Android importances (HIGH = 4).
     */
    fun belowWanted(current: Int, wanted: Int): Boolean = current < wanted
}

/** Corpo di `POST /v1/app/push/register`. */
@Serializable
data class PushRegistration(
    val endpoint: String,
    @SerialName("device_id") val deviceId: String,
    @SerialName("profile_label") val profileLabel: String? = null,
    val instance: String? = null,
    val p256dh: String? = null,
    val auth: String? = null,
    /** [PushApp]; null = Second Brain (what older servers assume anyway). */
    val app: String? = null,
)

/** Corpo di `DELETE /v1/app/push/register`. */
@Serializable
data class PushUnregistration(
    @SerialName("device_id") val deviceId: String,
    val instance: String? = null,
    val app: String? = null,
)

/**
 * Body of `POST /v1/app/push/apns/register` (SPEC §460): the APNs device token of an iOS app,
 * as hex, with the app's bundle id and the APNs environment its build belongs to.
 */
@Serializable
data class ApnsRegistration(
    @SerialName("device_token") val deviceToken: String,
    @SerialName("bundle_id") val bundleId: String,
    /** `sandbox` (Xcode/Debug builds) or `production` (TestFlight, App Store). */
    val environment: String,
    /** [PushApp] of the registering app. */
    val app: String,
    @SerialName("device_id") val deviceId: String? = null,
    /** Language of the system notification text the server picks (`en`, `it`, `fr`). */
    val locale: String? = null,
    val label: String? = null,
)

/** Body of `DELETE /v1/app/push/apns/register`. */
@Serializable
data class ApnsUnregistration(
    @SerialName("device_token") val deviceToken: String? = null,
    @SerialName("device_id") val deviceId: String? = null,
    val app: String? = null,
)

@Serializable
data class PushTestRequest(
    @SerialName("device_id") val deviceId: String? = null,
    val app: String? = null,
)

@Serializable
data class PushSendResult(val sent: Int = 0, val failed: Int = 0, val results: List<PushSendItem> = emptyList())

/**
 * Per-item outcome of `POST /v1/app/push/test`. `stale` = the registration
 * was made with a token that has since been revoked: the app must re-register.
 */
@Serializable
data class PushSendItem(
    @SerialName("device_id") val deviceId: String? = null,
    val ok: Boolean = false,
    val status: Int = 0,
    val stale: Boolean = false,
    val encrypted: Boolean = false,
    val error: String? = null,
)

/** `GET /v1/app/push/status?device_id=`: is THIS phone's registration healthy? */
@Serializable
data class PushStatus(
    val registered: Boolean = false,
    val healthy: Boolean = false,
    /** `not_registered` | `token_revoked` | `different_token` | `delivery_failing` | null */
    val reason: String? = null,
    val configured: Boolean = true,
    val encrypted: Boolean = false,
    val failures: Int = 0,
)

/** What the phone remembers about its last successful server registration of a profile. */
data class PushSyncRecord(val endpoint: String, val tokenFingerprint: String, val atMs: Long)

/** Why the phone (re-)registers its push endpoint on the server. */
enum class PushSyncReason(val log: String) {
    NEVER("never registered"),
    TOKEN_CHANGED("token changed"),
    ENDPOINT_CHANGED("new endpoint"),
    EXPIRED("last registration too old"),
    SERVER_UNHEALTHY("server reports the registration unhealthy"),
    FORCED("explicit request"),
}

/**
 * When to call `POST /v1/app/push/register` again. The UnifiedPush
 * distributor only reports an endpoint when it changes, so a new token
 * (re-onboarding, «Cambia token», a revoked token) would otherwise never
 * reach the server and pushes would be sent to a registration the phone can
 * no longer decrypt.
 */
object PushSyncPolicy {
    const val MAX_AGE_MS: Long = 7L * 24 * 60 * 60 * 1000

    /**
     * A message is acted on only if it arrived encrypted whenever the instance registered encryption keys: with keys
     * on the server, clear text means it did not come from the server (or its encryption was bypassed).
     */
    fun acceptMessage(decrypted: Boolean, keysRegistered: Boolean): Boolean = decrypted || !keysRegistered

    fun reason(
        last: PushSyncRecord?,
        endpoint: String,
        tokenFingerprint: String,
        nowMs: Long,
        serverHealthy: Boolean? = null,
        maxAgeMs: Long = MAX_AGE_MS,
    ): PushSyncReason? = when {
        last == null -> PushSyncReason.NEVER
        last.tokenFingerprint != tokenFingerprint -> PushSyncReason.TOKEN_CHANGED
        last.endpoint != endpoint -> PushSyncReason.ENDPOINT_CHANGED
        serverHealthy == false -> PushSyncReason.SERVER_UNHEALTHY
        nowMs - last.atMs > maxAgeMs || nowMs < last.atMs -> PushSyncReason.EXPIRED
        else -> null
    }

    /** Minimum gap between two forced fresh UnifiedPush registrations of a profile. */
    const val REKEY_MIN_GAP_MS: Long = 60L * 60 * 1000

    /** What a (re-)registration does with the Web Push keys. */
    enum class KeysAction {
        /** Keys stored: send them with the registration. */
        SEND_KEYS,
        /** No keys: ask the distributor for a fresh endpoint + keys instead (never register in plaintext). */
        FRESH_ENDPOINT,
        /** The distributor just gave an endpoint without keys (no encryption support): register as is. */
        REGISTER_PLAIN,
        /** No keys and a fresh endpoint was asked for recently: wait for it. */
        WAIT,
    }

    fun keysAction(hasKeys: Boolean, fromDistributor: Boolean, lastRekeyMs: Long?, nowMs: Long): KeysAction = when {
        hasKeys -> KeysAction.SEND_KEYS
        fromDistributor -> KeysAction.REGISTER_PLAIN
        lastRekeyMs != null && nowMs >= lastRekeyMs && nowMs - lastRekeyMs < REKEY_MIN_GAP_MS -> KeysAction.WAIT
        else -> KeysAction.FRESH_ENDPOINT
    }

    /** Text for the «Invia prova» result in settings. */
    fun testResultText(sent: Int, items: List<PushSendItem>): String = when {
        sent > 0 -> "Notifica di prova inviata: dovrebbe arrivare tra un attimo."
        items.any { it.stale } -> "La registrazione di questo telefono usava un token revocato: la sto rinnovando, riprova tra qualche secondo."
        items.isEmpty() -> "Il server non ha ancora l'endpoint di questo telefono: attendi qualche secondo e riprova."
        else -> "Il server non è riuscito a consegnarla: " +
            items.mapNotNull { it.error ?: it.status.takeIf { s -> s > 0 }?.let { s -> "HTTP $s" } }
                .distinct().joinToString("; ").ifBlank { "${items.size} errori" }
    }
}
