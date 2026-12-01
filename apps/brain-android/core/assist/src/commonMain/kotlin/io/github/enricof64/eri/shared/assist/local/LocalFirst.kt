// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileBinding
import io.github.enricof64.eri.shared.profile.ProfilesState
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer

/** Da dove arriva il testo del turno: cambia cosa conviene fare in locale. */
enum class TurnOrigin {
    /** Scritto (overlay o chat). */
    TYPED,
    /**
     * Trascritto dal server (STT online): il server ha GIÀ fatto partire il
     * modello cloud. Conviene intercettare solo il livello 0 (istantaneo); per
     * il livello 1 il cloud è già in corsa e costa quanto il modello locale.
     */
    VOICE_SERVER_STT,
    /** Trascritto sul telefono (STT locale di P4b, offline o modalità privata). */
    VOICE_LOCAL_STT,
}

/**
 * Il gancio che la sessione voce e la chat chiamano PRIMA del server: se
 * ritorna una risposta il turno è chiuso sul telefono, se ritorna null va al
 * server come sempre.
 */
fun interface LocalTurnHandler {
    suspend fun handle(text: String, origin: TurnOrigin, prompt: ConfirmationPrompt?): LocalReply?
}

/**
 * Router + esecuzione locale + coda offline, insieme. Le dipendenze sono
 * funzioni perché cambiano nel tempo (rete, modello scaricato, impostazioni).
 */
class LocalFirst(
    private val assistant: LocalAssistant,
    private val online: () -> Boolean,
    private val privateMode: () -> Boolean = { false },
    private val queue: OfflineQueue? = null,
    private val profileId: () -> String? = { null },
    private val now: () -> String? = { null },
    private val log: (String) -> Unit = {},
    /** Perché il server non c'è quando [online] è falso (solo per il motivo nei log). */
    private val offlineCause: () -> OfflineCause = { OfflineCause.OFFLINE },
    /** Una riga per OGNI decisione del router (Android: tag `BrainRouter`), vedi [RouteDecision.logLine]. */
    private val routeLog: (String) -> Unit = {},
) : LocalTurnHandler {

    /** L'ultima decisione presa (per i log e per i test). */
    var lastDecision: RouteDecision? = null
        private set

    fun decide(text: String, thinkingToggle: Boolean = false, hasImage: Boolean = false): RouteDecision {
        val on = online()
        return TierRouter.route(
            RouteInput(
                text = text,
                online = on,
                localModelReady = assistant.modelReady,
                thinkingToggle = thinkingToggle,
                privateMode = privateMode(),
                hasImage = hasImage,
                offlineCause = if (on) OfflineCause.OFFLINE else offlineCause(),
            ),
        ).also { lastDecision = it }
    }

    override suspend fun handle(text: String, origin: TurnOrigin, prompt: ConfirmationPrompt?): LocalReply? =
        when (val r = run(text, origin, prompt)) {
            is LocalOutcome.Handled -> r.reply
            is LocalOutcome.Escalate -> null
        }

    /** Come [handle], ma dice anche a che livello salire (la chat REST lo usa per scegliere `eri-high`). */
    suspend fun run(
        text: String,
        origin: TurnOrigin,
        prompt: ConfirmationPrompt?,
        thinkingToggle: Boolean = false,
        hasImage: Boolean = false,
    ): LocalOutcome {
        val d = decide(text, thinkingToggle, hasImage)
        routeLog("${d.logLine()} origine=${origin.name.lowercase()} «${text.take(60)}»")
        log("routing: livello ${d.tier.level} (${d.reason}) «${text.take(60)}»")
        if (origin == TurnOrigin.VOICE_SERVER_STT && d.tier != Tier.RULES) {
            // Il server sta già rispondendo a questa trascrizione: non lo si ferma per il livello 1.
            return LocalOutcome.Escalate(if (d.tier == Tier.CLOUD_THINKING) Tier.CLOUD_THINKING else Tier.CLOUD, "server_turn_started")
        }
        val out = assistant.handle(d, text, prompt)
        if (out is LocalOutcome.Handled && out.reply.deferred) {
            queue?.add(text, profileId(), now())
        }
        return out
    }
}

/** Una richiesta fatta offline che aspetta il server (SPEC §4.B). */
@Serializable
data class QueuedRequest(
    val id: String,
    val text: String,
    val profileId: String? = null,
    val createdAt: String? = null,
    val attempts: Int = 0,
)

/**
 * La coda delle richieste offline: piccola (≤ [max]), sul telefono
 * ([KeyValueStorage]), senza doppioni. Quando la rete torna si svuota con
 * [drain] e la risposta arriva come notifica.
 */
class OfflineQueue(
    private val storage: KeyValueStorage,
    private val key: String = "assist.offline_queue",
    private val max: Int = 20,
) {
    private val serializer = ListSerializer(QueuedRequest.serializer())
    private var seq = 0

    fun all(): List<QueuedRequest> = storage.getString(key)
        ?.let { runCatching { BrainJson.decodeFromString(serializer, it) }.getOrNull() }
        .orEmpty()

    private fun save(items: List<QueuedRequest>) {
        storage.putString(key, if (items.isEmpty()) null else BrainJson.encodeToString(serializer, items))
    }

    fun add(text: String, profileId: String?, createdAt: String?): QueuedRequest? {
        val t = text.trim()
        if (t.isEmpty()) return null
        val items = all()
        items.firstOrNull { it.text.equals(t, ignoreCase = true) && it.profileId == profileId }?.let { return it }
        val item = QueuedRequest("q${items.size}-${++seq}-${t.hashCode().toUInt()}", t, profileId, createdAt)
        save((items + item).takeLast(max))
        return item
    }

    fun remove(id: String) = save(all().filterNot { it.id == id })

    /** Every request of [profileId] goes (the profile was removed from the phone). */
    fun removeProfile(profileId: String) = save(all().filterNot { it.profileId == profileId })

    /**
     * Sends each request with ITS OWN profile (multi-user audit, finding 20):
     * [send] gets the owner, resolved once per request with
     * [ProfileBinding.ownerOf] — never the active profile. Requests whose
     * owner is gone, or old ones without a profile on a phone with more than
     * one profile (nobody can tell whose they are), are dropped unsent.
     */
    suspend fun drainBound(
        state: ProfilesState,
        send: suspend (QueuedRequest, Profile) -> String,
        notify: (QueuedRequest, Profile, String) -> Unit,
    ): Int {
        val orphans = all().filter { ProfileBinding.ownerOf(state, it.profileId) == null }
        if (orphans.isNotEmpty()) {
            val ids = orphans.map { it.id }.toSet()
            save(all().filterNot { it.id in ids })
        }
        return drain(
            send = { item ->
                val owner = ProfileBinding.ownerOf(state, item.profileId) ?: error("profile gone")
                send(item, owner)
            },
            notify = { item, answer -> ProfileBinding.ownerOf(state, item.profileId)?.let { notify(item, it, answer) } },
        )
    }

    fun clear() = save(emptyList())

    /**
     * Manda le richieste in coda, una alla volta, nell'ordine. [send] ritorna
     * la risposta del server (eccezione = ancora offline: ci si ferma e si
     * riprova la prossima volta); [notify] la mostra. Ritorna quante ne sono partite.
     * Dopo 3 tentativi falliti una richiesta si scarta (non deve bloccare la coda).
     */
    suspend fun drain(
        send: suspend (QueuedRequest) -> String,
        notify: (QueuedRequest, String) -> Unit,
        /** Solo le richieste di questo profilo (le altre aspettano che torni attivo il loro). */
        filter: (QueuedRequest) -> Boolean = { true },
    ): Int {
        var sent = 0
        for (item in all().filter(filter)) {
            val answer = try {
                send(item)
            } catch (e: kotlin.coroutines.cancellation.CancellationException) {
                throw e
            } catch (e: Exception) {
                val rest = all().map { if (it.id == item.id) it.copy(attempts = it.attempts + 1) else it }
                save(rest.filter { it.attempts < 3 })
                return sent
            }
            remove(item.id)
            notify(item, answer)
            sent++
        }
        return sent
    }
}

/**
 * La voce delle risposte locali (livelli 0-1): il server non c'è o non è
 * stato interpellato, quindi niente pocket-tts. Android: TextToSpeech di
 * sistema; al merge con P4b potrà essere Piper (sherpa-onnx).
 */
interface LocalSpeaker {
    /** Ritorna quando ha finito di parlare (o è stato fermato). */
    suspend fun speak(text: String, lang: String)
    fun stop() {}
}
