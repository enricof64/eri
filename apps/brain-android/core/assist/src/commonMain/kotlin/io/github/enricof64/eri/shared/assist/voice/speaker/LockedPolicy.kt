// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.speaker

import io.github.enricof64.eri.shared.assist.LockedTurn
import io.github.enricof64.eri.shared.assist.local.LocalText

/**
 * What ERI may do with the phone LOCKED when it recognises the owner's voice (SPEC §850.5,
 * docs/design/2026-12-08-voice-in-noise.md, extension (a)). Pragmatic, Siri-like: the point is to
 * unlock use, not to add friction, and anything with consequences still asks for the unlock.
 *
 * Only two categories can ever be "locked ok":
 * - [LOW_RISK] (on when the feature is on): general questions, web search, weather;
 * - [PERSONAL] (off until the person turns it on): calendar, tasks, contacts, memories, read only.
 *
 * "Acts or sends" (mail, messages, payments, calls, deleting, purchases, home control) and
 * "door/security" do not exist here: no setting can allow them from the lock screen, because a voice
 * can be imitated. Timers/alarms and time/date/weather stay with the local lock panel
 * ([io.github.enricof64.eri.shared.assist.KeyguardAssist]), as before.
 */
data class LockedPolicy(
    /** Master switch, Settings → Voice → «Da bloccato». Off by default. */
    val enabled: Boolean = false,
    /** Allow reading the owner's own data from the lock screen. Off by default. */
    val personal: Boolean = false,
) {
    /** Category ids the server understands (`/v1/app/locked-ask`). Empty = nothing is allowed. */
    fun categories(): List<String> = when {
        !enabled -> emptyList()
        personal -> listOf(LOW_RISK, PERSONAL)
        else -> listOf(LOW_RISK)
    }

    companion object {
        const val LOW_RISK = "low_risk"
        const val PERSONAL = "personal"
    }
}

/** Where a question asked on the lock screen goes. */
sealed class LockedRoute {
    /** The usual unlock prompt (biometrics/PIN), then the full Assist continues. */
    data object Unlock : LockedRoute()
    /** Ask the server with a closed, read-only tool set; it may still answer "needs unlock". */
    data class AskServer(val categories: List<String>) : LockedRoute()
}

object LockedRouting {
    /**
     * Only an open question ("personale" or "generale": not time/date/weather/timer/small talk, not a phone action) from a recognised
     * owner, with the setting on, goes to the server. Actions on the phone (`azione:*`) and everything
     * else keep today's behaviour: ask to unlock. **When in doubt, unlock.**
     */
    fun route(policy: LockedPolicy, turn: LockedTurn, ownerRecognised: Boolean, question: String = ""): LockedRoute {
        if (!ownerRecognised || policy.categories().isEmpty()) return LockedRoute.Unlock
        if (turn !is LockedTurn.NeedsUnlock || !turn.isOpenQuestion) return LockedRoute.Unlock
        if (looksLikeAction(question)) return LockedRoute.Unlock
        return LockedRoute.AskServer(policy.categories())
    }

    /**
     * A GENERAL open question (no sign of personal data, not an order) may be asked on the lock screen without any voice proof:
     * the server answers it with a fixed read-only tool set and a prompt that knows nothing about the owner
     * (`/v1/app/locked-general`). Personal questions and orders never take this path.
     */
    fun canAskGeneral(turn: LockedTurn, question: String): Boolean =
        turn is LockedTurn.NeedsUnlock && turn.isOpenQuestion && !turn.isPersonal && !looksLikeAction(question)

    /**
     * A second, cheap barrier on the phone (the server's toolset is read only anyway): a question that
     * starts like an order to DO something (send, call, pay, delete, switch, open, buy) never leaves
     * the lock screen. Whole words, three languages; a question that merely contains such a word later
     * ("who wrote this song") is not caught, and does not need to be: it can only read.
     */
    internal fun looksLikeAction(question: String): Boolean {
        val words = LocalText.normalize(question).split(' ').filter { it.isNotEmpty() }
        if (words.isEmpty()) return false
        val head = words.take(4)
        return head.any { it in ACTION_WORDS }
    }

    private val ACTION_WORDS = setOf(
        // it
        "manda", "mandami", "invia", "inviami", "scrivi", "scrivimi", "chiama", "chiamami", "telefona", "paga", "pagami", "compra", "ordina",
        "cancella", "elimina", "rimuovi", "accendi", "spegni", "apri", "chiudi", "blocca", "sblocca", "imposta", "metti", "crea", "aggiungi",
        "prenota", "condividi", "inoltra", "rispondi", "attiva", "disattiva", "installa", "ricorda", "ricordami", "segna", "salva",
        // en
        "send", "text", "call", "dial", "pay", "buy", "order", "delete", "remove", "turn", "switch", "open", "close", "lock", "unlock", "set",
        "put", "create", "add", "book", "share", "forward", "reply", "enable", "disable", "install", "remind", "save", "message",
        // fr
        "envoie", "envoyer", "ecris", "appelle", "appeler", "paie", "paye", "achete", "commande", "supprime", "efface", "allume", "eteins",
        "ouvre", "ferme", "verrouille", "deverrouille", "regle", "mets", "cree", "ajoute", "reserve", "partage", "transfere", "reponds",
        "active", "desactive", "installe", "rappelle", "enregistre",
    )
}

/**
 * Is the person who just spoke the owner? One short clip, scored once after it ended (not on the audio
 * path: the lock panel needs the transcript anyway, and this runs next to the transcription). Stricter
 * than the dialogue gate: a wrong "yes" here opens read access on a locked phone, a wrong "no" only
 * asks for the unlock, which is today's behaviour.
 */
object LockedVoiceCheck {
    /** Never below this, whatever "Standard"/"Strict" says for the dialogue gate. */
    const val MIN_ACCEPT = 0.50f
    /** Shorter clips than this (voiced audio) are not verified: "unknown" = unlock. */
    const val MIN_SAMPLES = 12_800 // 0.8 s at 16 kHz
    const val WINDOW = 24_000      // 1.5 s
    const val HOP = 12_000         // 0.75 s

    /** The windows to embed: 1.5 s every 0.75 s, or the whole clip when it is shorter than a window. */
    fun windows(size: Int): List<IntRange> {
        if (size < MIN_SAMPLES) return emptyList()
        if (size <= WINDOW) return listOf(0 until size)
        val out = ArrayList<IntRange>()
        var s = 0
        while (s + WINDOW <= size) { out += s until s + WINDOW; s += HOP }
        if ((size - WINDOW) % HOP != 0) out += (size - WINDOW) until size
        return out
    }

    /** Mean of the better half of the window scores: one noisy window cannot fail the owner nor pass a stranger alone. */
    fun clipScore(scores: List<Float>): Float? {
        if (scores.isEmpty()) return null
        val best = scores.sortedDescending().take((scores.size + 1) / 2)
        return best.average().toFloat()
    }

    fun isOwner(score: Float?, acceptAt: Float): Boolean = score != null && score >= maxOf(acceptAt, MIN_ACCEPT)
}
