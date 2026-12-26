// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.car

import io.github.enricof64.eri.shared.assist.voice.VoiceConfig
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.device.NameText

/**
 * SPEC §170: the orb on the car screen (ERI Chat in Android Auto). The same
 * five states as EriOrb v2 (`OrbMode` in core:designsystem); the car shows one
 * pre-rendered image per state, because a car template cannot animate.
 */
enum class CarOrb { IDLE, LISTENING, THINKING, SPEAKING, ERROR }

/** Where the call is, beyond the voice session's own phase. */
enum class CarCallStage {
    /** No call: the screen offers «Parla con ERI». */
    OFF,
    /** «Parla con ERI» tapped: the conversation is being created, the socket opened. */
    STARTING,
    /** The call runs: the voice session decides what the orb shows. */
    ACTIVE,
    /** The call could not start (no network, no profile): the orb turns rose. */
    FAILED,
}

/** What the car screen shows for one moment of the call. */
data class CarCallView(
    val orb: CarOrb,
    /** The status line: «Ti ascolto…», «Ci penso…», «ERI sta parlando». */
    val status: String,
    /** The last exchange, short («Tu: … · ERI: …»); empty before the first. */
    val lastExchange: String,
    /** The microphone permission is missing: tapping asks for it on the phone. */
    val needsMic: Boolean,
)

/**
 * The car call's pure logic (SPEC §170): orb state, status line, the end-of-call
 * phrases and the voice timings. The platform (app-chat `car/`) only draws it.
 */
object CarCall {
    /**
     * Turn-based voice for the car: ERI speaks, then listens again by herself.
     * NO barge-in: the head unit's echo cancellation is not guaranteed for the
     * voice-guidance channel ERI speaks on, and her own voice would cut her off.
     * A tap on «Parla con ERI» interrupts her instead. The waits are longer
     * than the pill's: at the wheel one answers later.
     */
    val VOICE = VoiceConfig(
        continuous = true,
        bargeIn = false,
        firstListenMs = 10_000,
        followupMs = 9_000,
        followupQuestionMs = 14_000,
    )

    fun orb(stage: CarCallStage, s: VoiceState): CarOrb = when (stage) {
        CarCallStage.OFF -> CarOrb.IDLE
        CarCallStage.STARTING -> CarOrb.THINKING
        CarCallStage.FAILED -> CarOrb.ERROR
        CarCallStage.ACTIVE -> when (s.phase) {
            VoicePhase.IDLE -> CarOrb.IDLE
            VoicePhase.CONNECTING, VoicePhase.THINKING, VoicePhase.CONFIRMING -> CarOrb.THINKING
            VoicePhase.LISTENING, VoicePhase.HEARING -> CarOrb.LISTENING
            VoicePhase.SPEAKING -> CarOrb.SPEAKING
            VoicePhase.ERROR -> CarOrb.ERROR
        }
    }

    /** [onPhone]: ERI is paused for a phone call (SPEC §172, [PhoneCallPause]). */
    fun view(stage: CarCallStage, s: VoiceState, error: String? = null, onPhone: Boolean = false): CarCallView {
        val needsMic = !s.micAvailable
        val status = when {
            onPhone && stage == CarCallStage.ACTIVE -> PHONE_CALL_STATUS
            stage == CarCallStage.FAILED -> "Non riesco a collegarmi" + (error?.let { ": " + CarDisplay.shorten(it, 50) } ?: "")
            needsMic && stage != CarCallStage.ACTIVE -> "Serve il microfono: tocca e concedilo sul telefono"
            stage == CarCallStage.OFF -> "Tocca «Parla con ERI» e parla"
            stage == CarCallStage.STARTING -> "Mi collego…"
            else -> when (s.phase) {
                VoicePhase.IDLE -> if (needsMic) "Serve il microfono: concedilo sul telefono" else "In pausa · tocca «Parla con ERI»"
                VoicePhase.CONNECTING -> "Mi collego…"
                VoicePhase.LISTENING, VoicePhase.HEARING -> "Ti ascolto…"
                VoicePhase.THINKING -> s.status?.takeIf { it.isNotBlank() }?.let { CarDisplay.shorten(it, 50) } ?: "Ci penso…"
                VoicePhase.SPEAKING -> "ERI sta parlando"
                VoicePhase.CONFIRMING -> "Aspetto la conferma"
                VoicePhase.ERROR -> "Non raggiungibile" + (s.error?.let { ": " + CarDisplay.shorten(it, 50) } ?: "")
            }
        }
        return CarCallView(orb(stage, s), status, lastExchange(s), needsMic)
    }

    /**
     * The last finished exchange, or the one under way: what the driver may
     * glance at when parked. Android Auto shortens it further while driving.
     */
    fun lastExchange(s: VoiceState): String {
        val (you, eri) = when {
            s.answer.isNotBlank() || s.transcript.isNotBlank() -> s.transcript to s.answer
            s.history.isNotEmpty() -> s.history.last().let { it.userText to it.answer }
            else -> return ""
        }
        val parts = listOfNotNull(
            you.takeIf { it.isNotBlank() }?.let { "Tu: " + CarDisplay.shorten(it, 50) },
            eri.takeIf { it.isNotBlank() }?.let { "ERI: " + CarDisplay.shorten(it, 90) },
        )
        return parts.joinToString(" · ")
    }

    /** SPEC §172: the status line while ERI waits for a phone call to end. */
    const val PHONE_CALL_STATUS = "In chiamata · riprendo quando finisce"

    /** Phrases that end the call when they are ALL the user said (normalised: lower case, no accents). */
    private val GOODBYE = listOf(
        "basta", "basta cosi", "basta grazie", "ciao", "ciao eri", "ciao ciao", "arrivederci", "a dopo", "fine",
        "fine chiamata", "fine conversazione", "chiudi", "chiudi la chiamata", "chiudi la conversazione", "termina",
        "riattacca", "abbiamo finito", "ho finito",
        // fr / en, for the other languages ERI speaks
        "au revoir", "salut", "c est tout", "bye", "goodbye", "that s all", "stop the call", "end call",
    )

    /** Courtesy words that do not change the meaning («ok basta grazie», «va bene ciao ERI»). */
    private val FILLER = setOf("ok", "okay", "va", "bene", "grazie", "allora", "dai", "eri", "merci", "thanks", "thank", "you")

    /** Kinds a spoken yes may approve in the car (SPEC §170.3); the server sends the same short list. */
    private val VOICE_APPROVABLE_KINDS = setOf("graph_refresh")

    /**
     * May the car listen for a spoken yes on this approval card (SPEC §170.3)? Only a read-only kind the
     * server marked approvable and gave a nonce for. Everything else (ops, credential, finance, mail, MCP,
     * ...) is decided on the phone: the car says so and never listens.
     */
    fun spokenApprovalAllowed(kind: String, canApprove: Boolean, nonce: String?): Boolean =
        canApprove && !nonce.isNullOrEmpty() && kind in VOICE_APPROVABLE_KINDS

    /**
     * Did the user say goodbye — and only that? «Basta», «ciao ERI», «ok
     * basta così grazie» end the call; «basta con le notizie, dimmi il meteo»
     * or «ciao, che tempo fa?» do not.
     */
    fun isGoodbye(text: String): Boolean {
        val tokens = NameText.tokens(text.replace('\'', ' ').replace('’', ' '))
        if (tokens.isEmpty() || tokens.size > 6) return false
        val goodbyes = GOODBYE.map { it.split(' ') }.sortedByDescending { it.size }
        var i = 0
        var found = false
        loop@ while (i < tokens.size) {
            for (g in goodbyes) {
                if (i + g.size <= tokens.size && tokens.subList(i, i + g.size) == g) {
                    i += g.size; found = true; continue@loop
                }
            }
            if (tokens[i] !in FILLER) return false
            i++
        }
        return found
    }

    /** What a tap on «Parla con ERI» does now. */
    enum class Tap { START, TOGGLE, ASK_MIC, NOTHING }

    fun tap(stage: CarCallStage, s: VoiceState): Tap = when {
        !s.micAvailable -> Tap.ASK_MIC
        stage == CarCallStage.OFF || stage == CarCallStage.FAILED -> Tap.START
        stage == CarCallStage.STARTING -> Tap.NOTHING
        s.phase == VoicePhase.CONFIRMING || s.phase == VoicePhase.CONNECTING -> Tap.NOTHING
        // listening → closes the sentence; thinking/speaking → interrupts and listens; idle/error → listens
        else -> Tap.TOGGLE
    }
}
