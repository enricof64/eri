// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull

/**
 * Approvazioni delle azioni sul server (P9 ops, 2026-10-07).
 *
 * ERI chiede di riavviare un container (o caricare/scaricare un modello,
 * avviare un progetto compose): il server NON esegue, manda una notifica
 * `approval` con i dati qui sotto e aspetta che il proprietario prema «Approva» o
 * «Nega». Solo `POST /v1/app/approvals/{id}` col nonce della notifica e il
 * token di QUESTA app fa partire l'azione; «Approva» chiede prima lo sblocco
 * del telefono (biometria o PIN).
 */

/** Dati della richiesta che arrivano nel push (`approval` del messaggio UnifiedPush). */
@Serializable
data class ApprovalPush(
    val id: String = "",
    val nonce: String? = null,
    val verb: String = "",
    val arg: String = "",
    val text: String = "",
    val requester: String = "",
    /** Secondi epoch della scadenza (richiesta). */
    val expires: Long = 0,
    /** Solo negli esiti (`approval_result`): executed | failed | denied. */
    val status: String? = null,
    /**
     * Where «Open» leads (ERI Code P3): e.g. `brain://code/<session id>` for an
     * approval of a Code session. Optional; only `brain://` links are kept.
     */
    @SerialName("open_link") val openLink: String? = null,
    /** SPEC §157.3: path of the card's picture (`/v1/app/approvals/{id}/image`), if any. */
    val image: String? = null,
    /** SPEC §157.3: label of «allow for this session», when the request offers it. */
    val remember: String? = null,
) {
    /** Una richiesta su cui si può agire dalla notifica: id e nonce ben formati. */
    val actionable: Boolean get() = ApprovalLogic.validId(id) && ApprovalLogic.validNonce(nonce)
}

/** Una richiesta come la restituisce `GET /v1/app/approvals[/{id}]`. */
@Serializable
data class ApprovalRequest(
    val id: String,
    val verb: String = "",
    val arg: String = "",
    val text: String = "",
    val requester: String = "",
    val channel: String = "",
    /** pending | approved | executed | failed | denied | expired | cancelled */
    val status: String = "pending",
    val created: Double = 0.0,
    val expires: Double = 0.0,
    @SerialName("expires_in") val expiresIn: Int = 0,
    /** Solo per le richieste in attesa, e solo al token dell'app. */
    val nonce: String? = null,
    val rc: Int? = null,
    /** Raw outcome of the action (often JSON): only for «Dettagli tecnici». */
    val result: String? = null,
    /** Human outcome from the server (2026-10-08); older servers: [ApprovalSummary.of]. */
    val summary: String? = null,
    @SerialName("decided_at") val decidedAt: Double? = null,
    val finished: Double? = null,
    /** SPEC §157.3: the card's picture and the «allow for this session» label. */
    val image: String? = null,
    val remember: String? = null,
) {
    val expiresMillis: Long get() = (expires * 1000).toLong()

    /** What to show as the outcome: the server's summary, else one derived here. */
    val humanResult: String? get() = summary?.takeIf { it.isNotBlank() } ?: ApprovalSummary.of(result)
}

/**
 * An approval shown IN a conversation (WebSocket `approval_request` /
 * `approval_update`, SPEC §26.3): what, who, why, parameters, and the nonce
 * only for a client that can approve.
 */
@Serializable
data class ApprovalCard(
    val id: String = "",
    val kind: String = "ops",
    val verb: String = "",
    val arg: String = "",
    val text: String = "",
    val title: String = "",
    val body: String = "",
    val agent: String = "",
    val params: JsonObject? = null,
    @SerialName("params_text") val paramsText: String = "",
    val status: String = "pending",
    val expires: Double = 0.0,
    @SerialName("can_approve") val canApprove: Boolean = false,
    val nonce: String? = null,
    @SerialName("open_link") val openLink: String? = null,
    val summary: String? = null,
    val result: String? = null,
    @SerialName("outcome_title") val outcomeTitle: String? = null,
    @SerialName("conversation_id") val conversationId: String? = null,
    /**
     * SPEC §157.3: the page with the element to click outlined (ERI's browser):
     * a path on the server, fetched with this app's token. Only ours are kept.
     */
    val image: String? = null,
    /** SPEC §157.3: the label of «allow for this session» (a second Approve), while pending. */
    val remember: String? = null,
    /** SPEC §312.1: the group of a batchable request (all pending cards with the same value form one card). */
    @SerialName("group_id") val groupId: String? = null,
    /** SPEC §312.1: the tool's own title, for the summary line of the group. */
    @SerialName("group_title") val groupTitle: String? = null,
    /** SPEC §312.1: `normal` | `higher`; a higher-risk item starts unselected and marked. */
    val risk: String = "normal",
    /** SPEC §312.1: what the item will do (16 hex), echoed back to approve it; only with `can_approve`. */
    val fingerprint: String? = null,
    /** SPEC §312.4: the readable outcome of an executed or failed request (raw, parsed by [ApprovalDisplay]). */
    val display: JsonObject? = null,
    /**
     * SPEC §420: `{verdict: match|mismatch|unknown, expected, found, field}`, only when the server's
     * outcome check is on. Not shown yet (the mismatch already words the outcome title); old servers: null.
     */
    @SerialName("outcome_check") val outcomeCheck: JsonObject? = null,
) {
    /** In a group (batchable), and not an ERI Code approval (never grouped here, SPEC §312.3). */
    val groupKey: String? get() = groupId?.takeIf { GROUP_ID.matches(it) && kind != "code" }

    val higherRisk: Boolean get() = risk == "higher"

    /** The picture's request id, when [image] is one of ours (else null: never fetched). */
    val imageId: String? get() = image?.let { IMAGE_PATH.matchEntire(it)?.groupValues?.get(1) }?.takeIf { it == id }

    /** «Consenti … per questa sessione» is offered (and still possible). */
    val canRemember: Boolean get() = !remember.isNullOrBlank() && status == "pending"

    val expiresMillis: Long get() = (expires * 1000).toLong()

    /** This client may answer here: approver token, valid nonce, still pending. */
    fun actionable(nowMillis: Long): Boolean =
        canApprove && ApprovalLogic.validNonce(nonce) && ApprovalLogic.canDecide(status, expiresMillis, nowMillis)

    /** A newer state of the same request (an update never brings the nonce back). */
    fun mergedWith(newer: ApprovalCard): ApprovalCard =
        newer.copy(nonce = newer.nonce ?: nonce.takeIf { newer.status == "pending" },
            canApprove = newer.canApprove || (canApprove && newer.status == "pending"),
            params = newer.params ?: params, paramsText = newer.paramsText.ifBlank { paramsText },
            title = newer.title.ifBlank { title }, body = newer.body.ifBlank { body },
            image = newer.image ?: image, remember = if (newer.status == "pending") newer.remember ?: remember else null,
            groupId = newer.groupId ?: groupId, groupTitle = newer.groupTitle ?: groupTitle,
            fingerprint = if (newer.status == "pending") newer.fingerprint ?: fingerprint else null,
            display = newer.display ?: display)

    private companion object {
        val GROUP_ID = Regex("^[0-9a-f]{24,32}$")
        val IMAGE_PATH = Regex("^/v1/app/approvals/([0-9a-f]{32})/image$")
    }
}

/** `GET /v1/history/conversations/{id}/approvals` (SPEC §47.2): the pending cards of a chat. */
@Serializable
data class ApprovalCardList(val results: List<ApprovalCard> = emptyList())

/** The in-chat cards of a conversation, by request id (pure, testable). */
object InlineApprovals {
    fun apply(cards: List<ApprovalCard>, incoming: ApprovalCard): List<ApprovalCard> {
        if (!ApprovalLogic.validId(incoming.id)) return cards
        val i = cards.indexOfFirst { it.id == incoming.id }
        val merged = if (i < 0) incoming else cards[i].mergedWith(incoming)
        // The fixed composer area is only for actionable requests.  Final
        // states are represented by the compact timeline event from §26.5.
        if (merged.status != "pending") return cards.filterNot { it.id == incoming.id }
        return if (i < 0) cards + merged else cards.toMutableList().also { it[i] = merged }
    }

    /** After a local decision (before the server's update arrives). */
    fun decided(cards: List<ApprovalCard>, id: String, approved: Boolean): List<ApprovalCard> =
        // Keep it until the authoritative update: the request may be
        // approved but still executing, and must not disappear prematurely.
        cards.map { if (it.id == id) it.copy(status = if (approved) "approved" else "denied", nonce = null) else it }
}

/**
 * A short human outcome of an action result (fallback for servers that do not
 * send `summary`): the result's own `summary`, else counts and a few names
 * from JSON; plain text as is. Never raw JSON. Mirrors approvals.summarize().
 */
object ApprovalSummary {
    private val NAME_KEYS = listOf("title", "titolo", "name", "nome", "label", "path", "id")
    private val SUMMARY_KEYS = listOf("summary", "riepilogo", "message", "messaggio")
    private val HEADER = Regex("^\\[[^\\]\\n]{1,120}]\\s*\\n")

    fun of(result: String?, limit: Int = 300): String? {
        if (result == null) return null
        val text = result.trim().replaceFirst(HEADER, "").trim()
        if (text.isEmpty()) return null
        val first = text.first()
        if (first != '{' && first != '[') return clip(text.split(Regex("\\s+")).joinToString(" "), limit)
        val el = runCatching { BrainJson.parseToJsonElement(text) }.getOrNull() ?: return null
        val parts = mutableListOf<String>()
        when (el) {
            is JsonObject -> {
                SUMMARY_KEYS.forEach { k ->
                    val v = (el[k] as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim()
                    if (!v.isNullOrEmpty()) return clip(v, limit)
                }
                el.forEach { (k, v) ->
                    when {
                        v is JsonPrimitive && v.booleanOrNull != null && !v.isString -> {
                            if (k.lowercase() in setOf("ok", "success") && v.booleanOrNull == false) parts += "non riuscito"
                        }
                        v is JsonPrimitive && !v.isString && (v.longOrNull != null || v.doubleOrNull != null) ->
                            parts += "${label(k)}: ${v.longOrNull ?: v.doubleOrNull}"
                        v is JsonArray -> if (v.isNotEmpty()) {
                            val names = names(v)
                            val more = if (v.size > names.size && names.isNotEmpty()) "…" else ""
                            parts += "${label(k)}: ${v.size}" + if (names.isNotEmpty()) " (${names.joinToString(", ")}$more)" else ""
                        }
                        v is JsonPrimitive && v.isString && k in setOf("status", "stato", "error", "errore") && v.content.isNotBlank() ->
                            parts += "${label(k)}: ${v.content.take(80)}"
                    }
                }
            }
            is JsonArray -> {
                val names = names(el)
                parts += "${el.size} elementi" + if (names.isNotEmpty()) ": ${names.joinToString(", ")}${if (el.size > names.size) "…" else ""}" else ""
            }
            else -> return null
        }
        return parts.joinToString(" · ").takeIf { it.isNotEmpty() }?.let { clip(it, limit) }
    }

    /** Pretty JSON for «Dettagli tecnici» (the raw text when it is not JSON). */
    fun details(result: String?): String? {
        val t = result?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        val el = runCatching { BrainJson.parseToJsonElement(t.replaceFirst(HEADER, "").trim()) }.getOrNull() ?: return t
        return runCatching { PrettyJson.encodeToString(JsonElement.serializer(), el) }.getOrDefault(t)
    }

    private val PrettyJson = kotlinx.serialization.json.Json { prettyPrint = true }

    private fun names(items: JsonArray, n: Int = 4): List<String> = items.mapNotNull { it ->
        when (it) {
            is JsonPrimitive -> it.contentOrNull?.takeIf { s -> s.isNotBlank() }
            is JsonObject -> NAME_KEYS.firstNotNullOfOrNull { k -> (it[k] as? JsonPrimitive)?.contentOrNull?.takeIf { s -> s.isNotBlank() } }
            JsonNull -> null
            else -> null
        }?.split(Regex("\\s+"))?.joinToString(" ")?.take(60)
    }.take(n)

    private fun label(k: String): String = k.replace('_', ' ').trim().replaceFirstChar { it.uppercase() }

    private fun clip(s: String, n: Int) = if (s.length <= n) s else s.take(n - 1) + "…"
}

@Serializable
data class ApprovalList(val results: List<ApprovalRequest> = emptyList())

/**
 * Corpo di `POST /v1/app/approvals/{id}`. `remember` (SPEC §157.3): approve AND
 * allow the same kind of step for the rest of the session (only when offered).
 */
@Serializable
data class ApprovalDecision(val decision: String, val nonce: String, val remember: Boolean = false) {
    companion object {
        const val APPROVE = "approve"
        const val DENY = "deny"
    }
}

object ApprovalLogic {
    private val HEX32 = Regex("^[0-9a-f]{32}$")

    fun validId(id: String?): Boolean = id != null && HEX32.matches(id)
    fun validNonce(nonce: String?): Boolean = nonce != null && HEX32.matches(nonce)

    /** Secondi che restano (mai negativi). */
    fun secondsLeft(expiresMillis: Long, nowMillis: Long): Long =
        ((expiresMillis - nowMillis) / 1000).coerceAtLeast(0)

    /** «1:45», «0:09». */
    fun countdown(expiresMillis: Long, nowMillis: Long): String {
        val s = secondsLeft(expiresMillis, nowMillis)
        return "${s / 60}:${(s % 60).toString().padStart(2, '0')}"
    }

    /** Si può ancora approvare o negare: in attesa e non scaduta. */
    fun canDecide(status: String, expiresMillis: Long, nowMillis: Long): Boolean =
        status == "pending" && expiresMillis > nowMillis

    /** The unlock prompt appears by itself only for a request that was fetched from the server and is still pending. */
    fun autoPrompt(autoApprove: Boolean, fetchedStatus: String?): Boolean = autoApprove && fetchedStatus == "pending"

    /** «Approve» needs the request as the server returned it ([fetched]) and still pending; a push nonce alone never approves. */
    fun canApprove(fetched: Boolean, status: String?): Boolean = fetched && status == "pending"

    /**
     * Language of the user-facing sentences below ("it" or anything else = English). The shared model has no
     * resources, so each app sets this once at start (Android: the app locale); the default is English.
     */
    var languageProvider: () -> String = { "en" }

    private fun it(lang: String) = lang.lowercase().startsWith("it")

    /** Frase per l'utente dello stato di una richiesta. */
    fun statusLabel(status: String, lang: String = languageProvider()): String {
        val i = it(lang)
        return when (status) {
            "pending" -> if (i) "In attesa della tua risposta" else "Waiting for your answer"
            "approved" -> if (i) "Approvata: in esecuzione…" else "Approved: running…"
            "executed" -> if (i) "Eseguita" else "Done"
            "failed" -> if (i) "Non riuscita" else "Failed"
            "denied" -> if (i) "Negata" else "Denied"
            "expired" -> if (i) "Scaduta" else "Expired"
            "cancelled" -> if (i) "Annullata" else "Cancelled"
            else -> status
        }
    }

    /**
     * Messaggio dopo una risposta dell'endpoint andata male: l'HTTP dice
     * perché (410 scaduta, 409 già decisa, 403 token/nonce, 404 inesistente).
     */
    fun errorLabel(status: Int, code: String?, lang: String = languageProvider()): String {
        val i = it(lang)
        return when {
            status == 410 -> if (i) "La richiesta è scaduta: non è stato eseguito nulla." else "The request has expired: nothing was run."
            status == 409 -> if (i) "Hai già risposto a questa richiesta." else "You have already answered this request."
            status == 404 -> if (i) "Richiesta inesistente per questo profilo." else "No such request for this profile."
            code == "approvals.nonce" -> if (i) "La notifica non corrisponde alla richiesta: non è stato eseguito nulla."
                else "The notification does not match the request: nothing was run."
            status == 403 -> if (i) "Questo profilo non può approvare azioni sul server." else "This profile cannot approve actions on the server."
            status == 503 -> if (i) "Le approvazioni non sono attive sul server." else "Approvals are not enabled on the server."
            status == 0 -> if (i) "Server irraggiungibile: riprova." else "Server unreachable: try again."
            else -> if (i) "Errore del server ($status)." else "Server error ($status)."
        }
    }

    /**
     * The detail view of a request that can no longer be decided says why
     * ("Already approved at 22:33", "Expired at 21:10"); null while pending.
     * `hhmm` formats epoch millis as local "HH:mm".
     */
    fun decidedLabel(status: String, decidedAtMillis: Long?, expiresMillis: Long, nowMillis: Long,
                     hhmm: (Long) -> String, lang: String = languageProvider()): String? {
        if (canDecide(status, expiresMillis, nowMillis)) return null
        val i = it(lang)
        val t = decidedAtMillis?.takeIf { it > 0 }?.let { hhmm(it) }
        val at = t?.let { if (i) " alle $it" else " at $it" } ?: ""
        return when (status) {
            "pending", "expired" -> if (i) "Scaduta alle ${hhmm(expiresMillis)}: non è stato eseguito nulla."
                else "Expired at ${hhmm(expiresMillis)}: nothing was run."
            "approved" -> if (i) "Già approvata$at: in esecuzione…" else "Already approved$at: running…"
            "executed" -> if (i) "Già approvata$at ed eseguita." else "Already approved$at and done."
            "failed" -> if (i) "Già approvata$at, ma non è riuscita." else "Already approved$at, but it failed."
            "denied" -> if (i) "Già negata$at: non è stato eseguito nulla." else "Already denied$at: nothing was run."
            "cancelled" -> if (i) "Annullata: non è stato eseguito nulla." else "Cancelled: nothing was run."
            else -> statusLabel(status, lang)
        }
    }

    /** Id stabile della notifica Android di una richiesta: l'esito sostituisce la domanda. */
    fun notificationId(approvalId: String): Int = ("approval:$approvalId").hashCode()
}
