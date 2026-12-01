// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.offline

/** Scelta dell'utente in Impostazioni → Voce offline. */
enum class VoicePreference {
    /** Server quando c'è e risponde bene, telefono altrimenti (default). */
    AUTO,
    /** «Privata»: tutto sul telefono anche online — l'audio non lascia mai il telefono. */
    PRIVATE,
}

/** Dove gira il turno: server (WebSocket, voce di ERI) o telefono (sherpa-onnx + modello locale). */
enum class VoiceRoute { SERVER, LOCAL }

enum class RouteReason {
    ONLINE,
    PRIVATE_MODE,
    NO_NETWORK,
    /** Il WebSocket non si è aperto (errore o oltre [NetworkThresholds.connectTimeoutMs]). */
    CONNECT_FAILED,
    /**
     * Le ultime connessioni sono state lente. NON più usato per decidere (dal
     * 2026-10-07 una connessione lenta ma riuscita resta sul server): resta per
     * compatibilità di log e annunci.
     */
    SLOW_NETWORK,
    /** Il server non ha risposto a un turno entro [NetworkThresholds.firstReplyTimeoutMs]. */
    TURN_TIMEOUT,
    /** Il WebSocket è caduto a metà conversazione. */
    CONNECTION_LOST,
}

data class RouteDecision(val route: VoiceRoute, val reason: RouteReason) {
    val local: Boolean get() = route == VoiceRoute.LOCAL

    /** La frase con cui l'Assist DICHIARA di essere passato al telefono (SPEC §4.C), nella lingua giusta. */
    fun announcement(lang: VoiceLang): String? = when (reason) {
        RouteReason.ONLINE -> null
        RouteReason.PRIVATE_MODE -> when (lang) {
            VoiceLang.IT -> "Modalità privata: rispondo dal telefono."
            VoiceLang.FR -> "Mode privé : je réponds depuis le téléphone."
            VoiceLang.EN -> "Private mode: answering on the phone."
        }
        RouteReason.SLOW_NETWORK, RouteReason.TURN_TIMEOUT -> when (lang) {
            VoiceLang.IT -> "La rete è lenta, rispondo dal telefono."
            VoiceLang.FR -> "Le réseau est lent, je réponds depuis le téléphone."
            VoiceLang.EN -> "The network is slow, answering on the phone."
        }
        else -> when (lang) {
            VoiceLang.IT -> "Sono offline, rispondo dal telefono."
            VoiceLang.FR -> "Je suis hors ligne, je réponds depuis le téléphone."
            VoiceLang.EN -> "I'm offline, answering on the phone."
        }
    }
}

/**
 * Soglie della rete «scarsa». Valori di partenza, DA TARARE sul telefono di prova:
 * - [connectTimeoutMs]: handshake + `hello` del WebSocket. In LAN/Tailscale
 *   sano è ~100-300 ms; 3 s vuol dire rete che non serve a una conversazione.
 * - [slowConnectMs]: una connessione riuscita ma più lenta di così conta
 *   come «lenta» (solo nei log: il server ha risposto, quindi si resta sul server).
 * - [firstReplyTimeoutMs]: da `audio_end`/`text` al primo messaggio del server
 *   per quel turno. Il server misurato (P1) manda `transcript` in ~0,4 s:
 *   6 s di silenzio vuol dire che qualcosa si è rotto per strada.
 */
data class NetworkThresholds(
    val connectTimeoutMs: Long = 3_000,
    val slowConnectMs: Long = 1_500,
    val slowStrikes: Int = 2,
    val firstReplyTimeoutMs: Long = 6_000,
    val cooldownMs: Long = 60_000,
)

/**
 * Memoria breve della salute della rete, fra un'apertura dell'Assist e l'altra.
 * Pura: il tempo arriva da fuori ([now] in ms), così si prova in modo
 * deterministico. Dopo un guasto si sta sul telefono per [NetworkThresholds.cooldownMs],
 * poi si riprova il server (che magari è tornato).
 */
class NetworkHealth(val thresholds: NetworkThresholds = NetworkThresholds()) {
    private var slowRun = 0
    private var badUntil = 0L
    private var badReason: RouteReason? = null

    /**
     * Una connessione riuscita. Lenta o no, il server HA risposto: dal
     * 2026-10-07 la regola è «server raggiungibile → server», quindi la lentezza
     * si conta (per i log, [slowConnections]) ma non manda più la voce sul
     * telefono. Il telefono interviene solo se il server non risponde
     * (connessione fallita, turno muto, WebSocket caduto a turno aperto).
     */
    fun onConnected(ms: Long, @Suppress("UNUSED_PARAMETER") now: Long) {
        slowRun = if (ms >= thresholds.slowConnectMs) slowRun + 1 else 0
    }

    /** Connessioni lente di fila (solo diagnostica). */
    val slowConnections: Int get() = slowRun

    fun onConnectFailed(now: Long) = markBad(RouteReason.CONNECT_FAILED, now)

    fun onTurnTimeout(now: Long) = markBad(RouteReason.TURN_TIMEOUT, now)

    fun onConnectionLost(now: Long) = markBad(RouteReason.CONNECTION_LOST, now)

    /** Un turno andato bene sul server: la rete è tornata buona. */
    fun onServerReply() {
        slowRun = 0
    }

    /** Il motivo per stare ancora sul telefono, o null se si può riprovare il server. */
    fun badReason(now: Long): RouteReason? = if (now < badUntil) badReason else null

    private fun markBad(reason: RouteReason, now: Long) {
        badReason = reason
        badUntil = now + thresholds.cooldownMs
        slowRun = 0
    }
}

/**
 * La regola, in un posto solo (SPEC §4.C):
 * privata → telefono; niente rete → telefono; server che non ha risposto di
 * recente → telefono fino alla fine della pausa; altrimenti server (con ripiego sul
 * telefono se la connessione o il turno falliscono, vedi [HybridAssistConnector]).
 */
object VoiceModePolicy {
    fun decide(pref: VoicePreference, networkAvailable: Boolean, health: NetworkHealth, now: Long): RouteDecision = when {
        pref == VoicePreference.PRIVATE -> RouteDecision(VoiceRoute.LOCAL, RouteReason.PRIVATE_MODE)
        !networkAvailable -> RouteDecision(VoiceRoute.LOCAL, RouteReason.NO_NETWORK)
        else -> health.badReason(now)?.let { RouteDecision(VoiceRoute.LOCAL, it) }
            ?: RouteDecision(VoiceRoute.SERVER, RouteReason.ONLINE)
    }
}
