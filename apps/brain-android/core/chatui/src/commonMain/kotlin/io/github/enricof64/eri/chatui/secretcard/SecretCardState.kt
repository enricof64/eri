// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.secretcard

/*
 * The secure setup card, shared by Android and iOS (docs/design/2026-11-17-conversational-setup.md §9-§11, SPEC §838) — the PURE part:
 * no Compose, no storage, no logging; mirrored from the web card (mem0-dashboard/js/chat/secret-card.js, tests/secret-card.test.mjs).
 *
 * The model asks for a card (`request_connector_setup`); the app draws a form from the connector's own field list; the person types the
 * key and presses Save; the app posts it to `/v1/secret-cards/{id}/save` — a route that is NOT part of the agent loop — and gets back
 * only an outcome. A value lives in a field of [SecretCardForm] for as long as the person types and is wiped by [SecretCardForm.wipe]
 * the moment the request body is built. It is never put in a saved-instance-state bundle: keep the form in a plain holder, not in
 * the saveable-state helper, and mark the screen secure (FLAG_SECURE on Android, no snapshot on iOS).
 */

/** `{id, nonce}` of a message's card, or null: the same shape check as the server's ids. */
data class SecretCardRef(val id: String, val nonce: String) {
    companion object {
        private val ID = Regex("^sc_[0-9a-f]{32}$")
        private val NONCE = Regex("^[0-9a-f]{8,64}$")

        fun of(id: String?, nonce: String?): SecretCardRef? =
            if (id != null && nonce != null && ID.matches(id) && NONCE.matches(nonce)) SecretCardRef(id, nonce) else null
    }
}

/** One field of the connector, as the server's card view lists it. A secret field never carries a value. */
data class SecretField(
    val key: String,
    val label: String,
    val type: String = "text",
    val required: Boolean = false,
    val secret: Boolean = false,
    val value: String = "",
    val isSet: Boolean = false,
    val placeholder: String = "",
    val help: String = "",
)

enum class SecretCardPhase {
    OPEN, SAVING, DONE, FAILED, EXPIRED, CANCELLED, READONLY;

    val isFinal: Boolean get() = this == DONE || this == FAILED || this == EXPIRED || this == CANCELLED || this == READONLY

    companion object {
        fun of(s: String?): SecretCardPhase = when (s) {
            "saving" -> SAVING; "done" -> DONE; "failed" -> FAILED; "expired" -> EXPIRED
            "cancelled" -> CANCELLED; "readonly" -> READONLY
            else -> OPEN
        }
    }
}

/** The closed outcome the server returns; [count] is an integer from the connector's probe, never text. */
data class SecretOutcome(val status: String, val count: Int? = null) {
    /** The i18n key suffix of the outcome line, or null for a status this client does not know (never shown as raw text). */
    val key: String? get() = if (status in KNOWN) status else null

    companion object {
        val KNOWN = setOf("connected", "auth_failed", "unreachable", "wrong_url", "blocked", "timeout", "failed", "saved_unverified", "cancelled", "stored")
    }
}

/** What the server's card view says; the form is rebuilt from it. */
data class SecretCardView(
    val ref: SecretCardRef,
    val connector: String,
    val label: String,
    val docs: String,
    val phase: SecretCardPhase,
    val tries: Int,
    val maxTries: Int,
    val fields: List<SecretField>,
    val outcome: SecretOutcome?,
)

/** The docs link comes from the connector registry, never from the model; still only http(s) is ever opened. */
fun safeDocsUrl(url: String?): String? {
    val u = url?.trim().orEmpty()
    return if (u.startsWith("https://") || u.startsWith("http://")) u else null
}

/**
 * The person's typing for one card. Plain Kotlin: the Compose/SwiftUI view reads it, the tests drive it. [toBody] builds the request and
 * wipes every value; a blank field means «keep what is stored», never «erase».
 */
class SecretCardForm(private val view: SecretCardView) {
    private val typed = mutableMapOf<String, String>()

    init {
        for (f in view.fields) if (!f.secret) typed[f.key] = f.value
    }

    fun set(key: String, text: String) {
        if (view.fields.any { it.key == key }) typed[key] = text
    }

    /** What the person has typed in [key] (the field shows it; nothing else reads it). */
    fun get(key: String): String = typed[key].orEmpty()

    /** The non-secret values typed so far: kept across a failed check, so only the secret has to be typed again. */
    fun plainValues(): Map<String, String> =
        view.fields.filter { !it.secret }.associate { it.key to typed[it.key].orEmpty() }

    /** The key of the first required field that is empty (a secret already stored counts as filled), or null. */
    fun missing(): String? {
        for (f in view.fields) {
            if (!f.required) continue
            if (typed[f.key].orEmpty().isNotBlank()) continue
            if (f.secret && f.isSet) continue
            return f.key
        }
        return null
    }

    val canSave: Boolean get() = view.phase == SecretCardPhase.OPEN && missing() == null

    /** The save request body `{nonce, values}`: only filled fields, trimmed. The form is wiped before this returns. */
    fun toBody(): SecretSaveBody {
        val values = typed.mapValues { it.value.trim() }.filterValues { it.isNotEmpty() }
        val body = SecretSaveBody(view.ref.nonce, values)
        wipe()
        return body
    }

    fun wipe() {
        for (k in typed.keys.toList()) typed[k] = ""
    }

    /** True while any value is held (a test and the screen's «leave this page» guard use it). */
    fun holdsValues(): Boolean = typed.values.any { it.isNotEmpty() }
}

/** The request of Save. [toString] never prints a value. */
class SecretSaveBody(val nonce: String, val values: Map<String, String>) {
    override fun toString(): String = "SecretSaveBody(fields=${values.keys.sorted()})"
}

/** The server's card, as the form needs it. [ref] carries the nonce the server only ever gave with the message. */
fun io.github.enricof64.eri.shared.secretcard.SecretCardDto.toView(ref: SecretCardRef): SecretCardView = SecretCardView(
    ref = ref,
    connector = connector,
    label = label,
    docs = docs,
    phase = SecretCardPhase.of(state),
    tries = tries,
    maxTries = maxTries,
    fields = fields.map {
        SecretField(it.key, it.label, it.type, it.required, it.secret, if (it.secret) "" else it.value, it.isSet, it.placeholder, it.help)
    },
    outcome = outcome?.let { SecretOutcome(it.status, it.count) },
)
