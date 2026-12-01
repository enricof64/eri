// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist

/**
 * Perché una sessione dell'Assist si chiude. Il [code] finisce nei log
 * (`BrainAssist`): ogni chiusura dice da dove viene.
 *
 * Nato dal telefono di prova del 2026-10-07: una VoiceInteractionSession rimasta aperta e
 * invisibile (finestra con isVisible=false che riceveva ancora onDisplayChanged)
 * bloccava il tasto laterale finché non si faceva `am force-stop`. Da allora la
 * sessione si chiude SEMPRE da sola quando non può più essere usata.
 */
enum class AssistEndReason(val code: String) {
    /** Tap outside the pill (accepted only once the pill is on screen, see [OutsideTapPolicy]). */
    TOUCH_OUTSIDE("touch_fuori"),
    /** The close button inside the pill. */
    CLOSE_BUTTON("tasto_chiudi"),
    /** System back while the Assist is open (onBackPressed). */
    BACK("back"),
    /** ACTION_SCREEN_OFF mentre l'Assist era aperto. */
    SCREEN_OFF("schermo_spento"),
    /** Il display della finestra non è più acceso (pieghevole chiuso, cambio di schermo). */
    DISPLAY_OFF("display_spento"),
    /** È comparsa la schermata di blocco (onLockscreenShown). */
    KEYGUARD("blocco_schermo"),
    /**
     * Aperto col telefono bloccato: la finestra della sessione non si disegna sopra
     * il blocco (telefono di prova, 07/10), quindi risponde il pannello minimo sopra il blocco
     * ([io.github.enricof64.eri.shared.assist.KeyguardAssist]) e la sessione si chiude del tutto.
     */
    LOCKED("telefono_bloccato"),
    /** La finestra non è visibile da troppo tempo. */
    NOT_VISIBLE("finestra_invisibile"),
    /** Nessuna attività (audio, input, azione in sospeso) per troppo tempo. */
    IDLE("inattività"),
    /** Eccezione in onShow / onCreateContentView / controller. */
    ERROR("errore"),
    /** "Continue in the chat app": the conversation goes on in the chat app. */
    CONTINUE_IN_CHAT("continua_in_chat"),
    ;

    companion object {
        /** Log code of a hide that the app did not ask for. */
        const val SYSTEM_CODE = "sistema"
    }
}

/**
 * Whether a tap outside the pill may close the Assist (foldable cover screen,
 * 07/10: show#2 and show#3 were closed as «utente» 500-900 ms after opening,
 * before the pill had ever been drawn). An outside tap counts only after
 * [graceMs] from onShow AND once the pill is actually on screen; anything
 * earlier is the tail of the gesture that opened the Assist, or a tap on an
 * empty screen by a user who cannot see the pill yet.
 */
object OutsideTapPolicy {
    const val GRACE_MS = 600L

    fun accept(msSinceShow: Long, pillVisible: Boolean, graceMs: Long = GRACE_MS): Boolean =
        pillVisible && msSinceShow >= graceMs
}

/**
 * Window size and insets of the Assist window, in px, as dispatched to the
 * view hierarchy. The pill is laid out only from a frame that is [ready]:
 * on a foldable's cover screen the first layout ran with a 0x0 window and no
 * insets (`window=0@0 nav=0 status=0`), so the pill landed in the bottom
 * 90 px, under the navigation bar, and was invisible.
 */
data class WindowFrame(
    val width: Int,
    val height: Int,
    val navBottom: Int,
    val imeBottom: Int,
    val tappableBottom: Int,
    val gesturesBottom: Int,
    val statusTop: Int,
    /** OnApplyWindowInsets has been delivered at least once to this window. */
    val insetsDispatched: Boolean,
) {
    val hasSize: Boolean get() = width > 0 && height > 0

    /** What must stay free at the bottom regardless of the keyboard. */
    val systemBottom: Int get() = maxOf(navBottom, tappableBottom, gesturesBottom)

    fun describe(): String =
        "${width}x$height insets=$insetsDispatched nav=$navBottom ime=$imeBottom tappable=$tappableBottom " +
            "gestures=$gesturesBottom status=$statusTop"
}

object PillLayout {
    /**
     * Past this delay from onShow a sized window whose insets are all zero is
     * accepted anyway (a device without bars): the pill must never stay hidden.
     */
    const val ZERO_INSETS_WAIT_MS = 1_200L

    fun ready(f: WindowFrame?, msSinceShow: Long): Boolean {
        if (f == null || !f.hasSize || !f.insetsDispatched) return false
        val anyInset = f.statusTop > 0 || f.systemBottom > 0
        return anyInset || msSinceShow >= ZERO_INSETS_WAIT_MS
    }

    /** The pill's bottom edge falls under the system bars (or outside the window). */
    fun overflows(pillTop: Float, pillBottom: Float, f: WindowFrame): Boolean =
        pillTop < -1f || pillBottom > f.height - f.systemBottom + 1f
}

/** Cosa sta facendo l'Assist in questo momento, visto dalla guardia. */
data class AssistActivity(
    /** Microfono aperto, utente che parla, ERI che pensa o parla. */
    val voiceBusy: Boolean,
    /** Una scheda di conferma aspetta l'utente. */
    val pendingAction: Boolean,
    /** La finestra della sessione è visibile (decorView mostrata, finestra VISIBLE). */
    val windowVisible: Boolean,
)

/**
 * La guardia della sessione, pura (il tempo arriva da fuori in ms): la sessione
 * Android la interroga ogni secondo mentre è aperta e chiude se [check]
 * restituisce un motivo.
 *
 * - finestra invisibile per più di [invisibleTimeoutMs] (dopo una tolleranza
 *   d'apertura di [showGraceMs]: la finestra diventa visibile un attimo dopo onShow);
 * - nessuna attività per [idleTimeoutMs]: niente voce, niente input, niente
 *   conferma in sospeso. Lo schermo resta acceso (FLAG_KEEP_SCREEN_ON) finché
 *   l'Assist è aperto, quindi un Assist dimenticato va chiuso.
 */
class AssistSessionGuard(
    val idleTimeoutMs: Long = 90_000,
    val invisibleTimeoutMs: Long = 4_000,
    val showGraceMs: Long = 1_500,
) {
    private var shownAt = -1L
    private var lastActivityAt = 0L
    private var invisibleSince = -1L

    val shown: Boolean get() = shownAt >= 0

    fun onShow(now: Long) {
        shownAt = now
        lastActivityAt = now
        invisibleSince = -1L
    }

    fun onHide() {
        shownAt = -1L
        invisibleSince = -1L
    }

    /** Qualcosa è successo: audio, testo scritto, tocco, nuova risposta. */
    fun onActivity(now: Long) {
        lastActivityAt = now
    }

    fun check(now: Long, a: AssistActivity): AssistEndReason? {
        if (!shown) return null
        if (!a.windowVisible && now - shownAt >= showGraceMs) {
            if (invisibleSince < 0) invisibleSince = now
            if (now - invisibleSince >= invisibleTimeoutMs) return AssistEndReason.NOT_VISIBLE
        } else if (a.windowVisible) {
            invisibleSince = -1L
        }
        if (a.voiceBusy || a.pendingAction) {
            lastActivityAt = now
            return null
        }
        return if (now - lastActivityAt >= idleTimeoutMs) AssistEndReason.IDLE else null
    }
}

/**
 * Perché la pillola NON è comparsa a un'apertura (`show#N` senza `pillola show#N`
 * nei log del telefono di prova: 16 contro 4). Il primo fatto falso è il motivo.
 */
data class PillFacts(
    val contentViewCreated: Boolean,
    val controllerPresent: Boolean,
    val windowAttached: Boolean,
    val windowVisible: Boolean,
    /** La sessione si è chiusa prima che la pillola fosse misurata. */
    val hiddenBeforeRender: Boolean,
    /** La composizione è partita (il pannello ha ricevuto lo showId) ma non ha misurato la pillola. */
    val composed: Boolean,
    val displayOn: Boolean = true,
    /** The window had a real size and insets (see [PillLayout.ready]). */
    val layoutReady: Boolean = true,
)

object PillDiagnosis {
    fun reason(f: PillFacts): String = when {
        f.hiddenBeforeRender -> "sessione chiusa prima del rendering"
        !f.contentViewCreated -> "vista del pannello mai creata (onCreateContentView non chiamato)"
        !f.controllerPresent -> "controller assente"
        !f.windowAttached -> "finestra non agganciata"
        !f.displayOn -> "display spento"
        !f.windowVisible -> "finestra non visibile"
        !f.layoutReady -> "finestra senza dimensioni o insets (layout non pronto)"
        !f.composed -> "composizione non partita"
        else -> "pillola non misurata (fuori layout o animazione ferma)"
    }
}


/** Cosa fare dopo che la sessione è stata nascosta. */
enum class HideFollowUp {
    NONE,
    /** Telefono bloccato: apri il pannello minimo sopra il blocco. */
    LOCK_PANEL,
    /**
     * Nascosta dal sistema prima di disegnarsi, appena aperta e senza blocco:
     * il caso del telefono di prova col tasto laterale + impronta, dove lo sblocco in corso
     * nasconde la sessione dopo ~800 ms. Si riapre UNA volta, a sblocco finito.
     */
    RESHOW,
}

data class HideFacts(
    /** Il motivo della chiusura chiesta da noi; null = l'ha nascosta il sistema. */
    val endingReason: AssistEndReason?,
    /** La pillola è stata disegnata (o la finestra è stata visibile) in questo show. */
    val rendered: Boolean,
    val windowHasDisplay: Boolean,
    val keyguardLocked: Boolean,
    val msSinceShow: Long,
    /** C'è già stata una riapertura automatica da poco: niente cicli. */
    val retriedRecently: Boolean,
    /**
     * Il telefono si è sbloccato da pochi secondi (ACTION_USER_PRESENT). Senza
     * questo, una sessione chiusa col tasto Home prima di disegnarsi verrebbe
     * riaperta contro la volontà dell'utente (visto sull'emulatore).
     */
    val unlockedRecently: Boolean = false,
)

/** [finish] is always true: every hide ends the session (see [AssistHidePolicy]). */
data class HideDecision(val followUp: HideFollowUp, val why: String) {
    val finish: Boolean get() = true
}

/**
 * La decisione di onHide, pura. Rule (telefono di prova, 07/10): EVERY hide ends the
 * session with finish(), whatever the reason. A session left attached and
 * invisible (all the field closes had `finish=false`) keeps the
 * VoiceInteractionSession window around, and the following openings no longer
 * reach the app (`setSessionWindowVisible does not match active session`).
 * The next side-key press starts a fresh session. The only extra is the
 * follow-up: lock panel, or one re-show through the service after an unlock.
 */
object AssistHidePolicy {
    const val RESHOW_WINDOW_MS = 3_000L

    fun decide(f: HideFacts): HideDecision {
        f.endingReason?.let { return HideDecision(HideFollowUp.NONE, "chiusura chiesta dall'app: ${it.code}") }
        if (!f.rendered) {
            if (f.keyguardLocked) return HideDecision(HideFollowUp.LOCK_PANEL, "nascosta dal sistema prima del rendering, telefono bloccato")
            if (f.unlockedRecently && f.msSinceShow < RESHOW_WINDOW_MS && !f.retriedRecently) {
                return HideDecision(HideFollowUp.RESHOW, "nascosta dal sistema prima del rendering dopo ${f.msSinceShow} ms durante lo sblocco")
            }
            return HideDecision(HideFollowUp.NONE, "nascosta dal sistema prima del rendering")
        }
        if (!f.windowHasDisplay) return HideDecision(HideFollowUp.NONE, "finestra senza display")
        return HideDecision(HideFollowUp.NONE, "nascosta dal sistema dopo il rendering")
    }
}
