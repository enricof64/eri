// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.assist.ExecutedAction
import io.github.enricof64.eri.shared.assist.voice.monotonicMs
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.model.ToolTiming
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.withTimeout

/** Un turno risolto sul telefono (livello 0 o 1). */
data class LocalReply(
    val text: String,
    val tier: Tier,
    /** Perché questo livello (dal [TierRouter] o dall'esito del modello). */
    val reason: String,
    val actions: List<ExecutedAction> = emptyList(),
    /** Dal testo alla risposta pronta, sul telefono. */
    val ms: Long = 0,
    val lang: String = "it",
    /** Serviva il server e non c'era: la richiesta è (da mettere) in coda. */
    val deferred: Boolean = false,
    val offline: Boolean = false,
    /** Tempo del solo modello locale, se usato. */
    val modelMs: Long? = null,
) {
    /** Gli stessi `timings` dei turni del server, con `tier` (SPEC §4.B). */
    fun timings(): Timings = Timings(
        total = ms.toDouble(),
        llmTotal = modelMs?.toDouble(),
        tools = actions.map { ToolTiming(it.action.name, null, it.ok, source = "local:L${tier.level}") },
        model = when (tier) {
            Tier.RULES -> "regole"
            Tier.LOCAL_MODEL -> if (modelMs != null) "locale" else "telefono"
            else -> null
        },
        tier = tier.level,
    )
}

/** Esito del tentativo locale. */
sealed class LocalOutcome {
    data class Handled(val reply: LocalReply) : LocalOutcome()
    /** Il telefono non basta: si va al server a questo livello (2 o 3). */
    data class Escalate(val tier: Tier, val reason: String) : LocalOutcome()
}

/**
 * Esegue i livelli 0 e 1 decisi dal [TierRouter]: le regole con il Device
 * Agent di sempre (stesse conferme, stessi permessi), il modello locale con
 * uscita JSON vincolata. Se il modello non è sicuro o chiede dati del server,
 * e il server c'è, rimanda su ([LocalOutcome.Escalate]).
 */
class LocalAssistant(
    private val agent: DeviceAgent?,
    private val model: LocalModel?,
    private val localTime: () -> String? = { null },
    /**
     * Strumenti che esistono SOLO sul telefono e non si annunciano al server
     * (meteo via Open-Meteo, ora, batteria/rete, prossima sveglia: vedi
     * [LocalInfoRules.PHONE_ONLY_TOOLS]). Solo lettura: nessuna conferma.
     */
    private val info: DeviceAgent? = null,
    /** Sotto questa confidenza, online, la risposta del modello locale cede al cloud. */
    private val minConfidence: Double = 0.6,
    /** Comprende il caricamento a freddo del modello (secondi): per questo si fa il prewarm quando si è offline. */
    private val modelTimeoutMs: Long = 30_000,
    private val clock: () -> Long = monotonicMs(),
) {
    private var seq = 0

    val modelReady: Boolean get() = model?.ready == true

    suspend fun handle(decision: RouteDecision, text: String, prompt: ConfirmationPrompt?): LocalOutcome {
        val t0 = clock()
        return when (decision.tier) {
            Tier.RULES -> runRule(decision, prompt, t0)
            Tier.LOCAL_MODEL -> runModel(decision, text, prompt, t0)
            Tier.CLOUD, Tier.CLOUD_THINKING -> LocalOutcome.Escalate(decision.tier, decision.reason)
        }
    }

    /** Lo strumento giusto: quelli solo-telefono ([info]) o il Device Agent di sempre. */
    private fun agentFor(tool: String): DeviceAgent? =
        info?.takeIf { a -> a.tools.any { it.name == tool } } ?: agent

    private fun allSpecs() = agent?.specs().orEmpty() + info?.specs().orEmpty().filter { s -> agent?.specs().orEmpty().none { it.name == s.name } }

    /** Domanda informativa senza server (meteo, agenda, batteria…): si legge e si risponde, niente modello. */
    private suspend fun runInfo(decision: RouteDecision, rule: LocalRuleMatch, prompt: ConfirmationPrompt?, t0: Long): LocalOutcome {
        val args = LocalInfoRules.resolve(rule, localTime())
        val action = DeviceAction(id = "local-${++seq}", name = rule.tool, args = args, risk = Risk.LOW, confirmText = null)
        // Nessuno ha lo strumento (es. trasporto senza strumenti solo-telefono): come «serve il server».
        val a = agentFor(rule.tool)?.takeIf { ag -> ag.tools.any { it.name == rule.tool } } ?: return LocalOutcome.Handled(
            LocalReply(Phrases.deferred(rule.lang), Tier.RULES, decision.reason, ms = clock() - t0, lang = rule.lang, deferred = true, offline = !decision.online),
        )
        val r = a.execute(action, prompt, source = "local:L0")
        val executed = ExecutedAction(action, r.ok, r.error ?: r.result?.toString())
        val text = if (r.ok) LocalAnswers.format(rule.tool, args, r.result, rule.lang) ?: Phrases.done(rule.lang)
        else LocalAnswers.failure(rule.lang, r.error)
        return LocalOutcome.Handled(
            LocalReply(text, Tier.RULES, decision.reason, listOf(executed), clock() - t0, rule.lang, offline = !decision.online),
        )
    }

    private suspend fun runRule(decision: RouteDecision, prompt: ConfirmationPrompt?, t0: Long): LocalOutcome {
        val rule = decision.rule ?: return LocalOutcome.Escalate(Tier.CLOUD, "rule_missing")
        if (rule.rule.startsWith("info:")) return runInfo(decision, rule, prompt, t0)
        val action = DeviceAction(id = "local-${++seq}", name = rule.tool, args = rule.args, risk = Risk.LOW, confirmText = rule.say)
        val agent = agent ?: return LocalOutcome.Escalate(Tier.CLOUD, "no_device_agent")
        val r = agent.execute(action, prompt, source = "local:L0")
        val executed = ExecutedAction(action, r.ok, r.error ?: r.result?.toString())
        if (!r.ok && decision.online && isNotFound(r.error)) {
            // «apri Pippo» senza un'app Pippo: forse il cloud capisce meglio cosa si voleva.
            return LocalOutcome.Escalate(Tier.CLOUD, "rule_failed")
        }
        val text = if (r.ok) rule.say else failure(rule.lang, r.error)
        return LocalOutcome.Handled(
            LocalReply(text, Tier.RULES, decision.reason, listOf(executed), clock() - t0, rule.lang, offline = !decision.online),
        )
    }

    private suspend fun runModel(decision: RouteDecision, text: String, prompt: ConfirmationPrompt?, t0: Long): LocalOutcome {
        val lang = LocalRules.languageOf(text)
        val offline = !decision.online
        fun deferred(reason: String) = LocalOutcome.Handled(
            LocalReply(Phrases.deferred(lang), Tier.LOCAL_MODEL, reason, ms = clock() - t0, lang = lang, deferred = true, offline = offline),
        )
        if (decision.deferred) return deferred(decision.reason)
        val model = model?.takeIf { it.ready }
            ?: return if (offline) deferred("offline_no_model") else LocalOutcome.Escalate(Tier.CLOUD, "no_local_model")

        val specs = allSpecs()
        val names = specs.map { it.name }
        val m0 = clock()
        val raw = try {
            withTimeout(modelTimeoutMs) {
                model.generate(
                    LocalModelRequest(
                        system = LocalPrompt.system(specs, online = !offline),
                        user = LocalPrompt.user(text, localTime()),
                        jsonSchema = LocalPrompt.schema(names),
                    ),
                )
            }
        } catch (e: TimeoutCancellationException) {
            return if (offline) deferred("local_timeout") else LocalOutcome.Escalate(Tier.CLOUD, "local_timeout")
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return if (offline) deferred("local_error") else LocalOutcome.Escalate(Tier.CLOUD, "local_error")
        }
        val modelMs = clock() - m0
        return when (val reply = LocalModelReply.parse(raw, names.toSet())) {
            is LocalModelReply.ToolCall -> {
                if (!offline && reply.confidence < minConfidence) return LocalOutcome.Escalate(Tier.CLOUD, "low_confidence")
                val agent = agentFor(reply.name) ?: return LocalOutcome.Escalate(Tier.CLOUD, "no_device_agent")
                val spec = specs.first { it.name == reply.name }
                val action = DeviceAction(
                    id = "local-${++seq}", name = reply.name, args = reply.args, risk = spec.risk,
                    confirmText = reply.say,
                )
                // Il Device Agent applica le stesse regole del server: SMS e chiamate chiedono SEMPRE conferma.
                val r = agent.execute(action, prompt, source = "local:L1")
                val executed = ExecutedAction(action, r.ok, r.error ?: r.result?.toString())
                // Uno strumento che LEGGE (meteo, agenda, rubrica…): la risposta è il suo risultato,
                // non la frase che il modello ha scritto prima di vederlo.
                val say = if (r.ok) LocalAnswers.format(reply.name, reply.args, r.result, lang) ?: reply.say ?: Phrases.done(lang)
                else failure(lang, r.error)
                LocalOutcome.Handled(
                    LocalReply(say, Tier.LOCAL_MODEL, decision.reason, listOf(executed), clock() - t0, lang, offline = offline, modelMs = modelMs),
                )
            }
            is LocalModelReply.Answer -> {
                if (!offline && reply.confidence < minConfidence) return LocalOutcome.Escalate(Tier.CLOUD, "low_confidence")
                val say = if (offline) Phrases.offlinePrefix(lang) + reply.text else reply.text
                LocalOutcome.Handled(
                    LocalReply(say, Tier.LOCAL_MODEL, decision.reason, emptyList(), clock() - t0, lang, offline = offline, modelMs = modelMs),
                )
            }
            is LocalModelReply.Escalate, is LocalModelReply.Invalid ->
                if (offline) deferred(if (reply is LocalModelReply.Invalid) "local_invalid" else "local_escalated")
                else LocalOutcome.Escalate(Tier.CLOUD, if (reply is LocalModelReply.Invalid) "local_invalid" else "local_escalated")
        }
    }

    private fun isNotFound(error: String?): Boolean =
        error != null && (error.startsWith("not_found") || error.startsWith("nessuna app"))

    // Gli errori strutturati (permission_required[…]: …) hanno già una frase leggibile dopo i due punti.
    private fun failure(lang: String, error: String?): String = LocalAnswers.failure(lang, error)
}

/** Le frasi che il telefono dice da solo, nelle tre lingue. */
object Phrases {
    fun offlinePrefix(lang: String) = when (lang) {
        "fr" -> "Je suis hors ligne, je réponds en local : "
        "en" -> "I'm offline, answering locally: "
        else -> "Sono offline, rispondo in locale: "
    }

    fun deferred(lang: String) = when (lang) {
        "fr" -> "Je suis hors ligne et il me faut le serveur pour ça. Je le mets en attente et je te préviens dès que la connexion revient."
        "en" -> "I'm offline and this needs the server. I've queued it and will let you know when I'm back online."
        else -> "Sono offline e per questo mi serve il server. La metto in coda e ti avviso appena torna la connessione."
    }

    fun done(lang: String) = when (lang) {
        "fr" -> "C'est fait"
        "en" -> "Done"
        else -> "Fatto"
    }

    fun failed(lang: String) = when (lang) {
        "fr" -> "Je n'y suis pas arrivé"
        "en" -> "I couldn't do it"
        else -> "Non ci sono riuscito"
    }
}
