// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Archivio delle notifiche (sezione «Notifiche», `GET /v1/app/notifications`).
 *
 * Il server archivia OGNI notifica che manda (briefing, promemoria, allarmi,
 * messaggi, lavori) con il testo completo, anche quando nessun canale l'ha
 * consegnata: qui l'app la ritrova dopo che il cassetto di Android l'ha persa.
 */
@Serializable
data class InboxNotification(
    val id: String,
    val category: String = "job",
    val title: String = "",
    val body: String = "",
    @SerialName("deep_link") val deepLink: String? = null,
    val source: String? = null,
    /** Secondi epoch (UTC). */
    @SerialName("created_at") val createdAt: Double = 0.0,
    /** `pending` | `delivered` | `undelivered` (nessun canale l'ha consegnata). */
    val status: String = "delivered",
    val error: String? = null,
    val read: Boolean = false,
    /** SPEC 705: the proactive event this alert is about, only when the server allows resuming it in a chat (owner, flag on). */
    @SerialName("resume_event") val resumeEvent: String? = null,
) {
    val undelivered: Boolean get() = status == "undelivered"
    val kind: InboxCategory get() = InboxCategory.of(category)
    val createdAtMillis: Long get() = (createdAt * 1000).toLong()
}

@Serializable
data class InboxPage(
    val results: List<InboxNotification> = emptyList(),
    /** Cursore per la pagina successiva (`before=`); null = finite. */
    @SerialName("next_before") val nextBefore: Double? = null,
    val unread: Int = 0,
)

/** `POST /v1/proactive/events/{id}/chat` (SPEC 705): the conversation of an infra alert; [deepLink] is `brain://chat/<id>`. */
@Serializable
data class AlertChat(
    @SerialName("conversation_id") val conversationId: String,
    @SerialName("deep_link") val deepLink: String,
    val created: Boolean = false,
)

@Serializable
data class InboxUnread(val unread: Int = 0)

@Serializable
data class InboxReadResult(val notification: InboxNotification? = null, val unread: Int = 0)

@Serializable
data class InboxCountResult(val marked: Int = 0, val deleted: String? = null, val unread: Int = 0)

/** Le categorie del server (notify.CATEGORIES), con nome italiano. */
enum class InboxCategory(val key: String, val label: String) {
    BRIEFING("briefing", "Briefing"),
    REMINDER("reminder", "Promemoria"),
    ALERT("alert", "Allarmi"),
    MESSAGE("message", "Messaggi"),
    JOB("job", "Sistema"),
    APPROVAL("approval", "Approvazioni");

    companion object {
        fun of(key: String?): InboxCategory = entries.firstOrNull { it.key == key } ?: JOB
    }
}

/** Un giorno dell'elenco: chiave (es. `2026-10-04`) e le sue notifiche, più recenti prima. */
data class InboxDay(val key: String, val items: List<InboxNotification>)

object InboxLogic {
    /**
     * Raggruppa per giorno mantenendo l'ordine (il server le manda già dalla
     * più recente). `dayOf` traduce l'istante in chiave di giorno nel fuso del
     * telefono: sta fuori perché commonMain non ha un calendario.
     */
    fun groupByDay(items: List<InboxNotification>, dayOf: (Long) -> String): List<InboxDay> {
        val out = ArrayList<InboxDay>()
        for (n in items) {
            val k = dayOf(n.createdAtMillis)
            if (out.isNotEmpty() && out.last().key == k) {
                out[out.size - 1] = out.last().copy(items = out.last().items + n)
            } else {
                out += InboxDay(k, listOf(n))
            }
        }
        return out
    }

    /** Unisce una pagina successiva senza doppioni (stesso id = vince la versione nuova). */
    fun append(current: List<InboxNotification>, more: List<InboxNotification>): List<InboxNotification> {
        val seen = current.map { it.id }.toHashSet()
        return current + more.filter { it.id !in seen }
    }

    fun markRead(items: List<InboxNotification>, id: String): List<InboxNotification> =
        items.map { if (it.id == id) it.copy(read = true) else it }

    fun markAllRead(items: List<InboxNotification>): List<InboxNotification> = items.map { it.copy(read = true) }
}

/**
 * Ultima pagina (senza filtri) per profilo, per vedere le notifiche anche
 * senza rete. Una sola pagina: è un ripiego, non un archivio.
 */
class InboxCache(private val storage: KeyValueStorage) {
    private fun key(profileId: String) = "inbox.cache.$profileId"

    fun load(profileId: String): InboxPage? = storage.getString(key(profileId))?.let {
        runCatching { BrainJson.decodeFromString(InboxPage.serializer(), it) }.getOrNull()
    }

    fun save(profileId: String, page: InboxPage) {
        storage.putString(key(profileId), BrainJson.encodeToString(InboxPage.serializer(), page.copy(results = page.results.take(MAX))))
    }

    fun clear(profileId: String) = storage.putString(key(profileId), null)

    companion object { const val MAX = 100 }
}
