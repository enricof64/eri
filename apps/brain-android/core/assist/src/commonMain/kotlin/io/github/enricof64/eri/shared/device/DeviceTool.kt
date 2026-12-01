// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

import io.github.enricof64.eri.shared.assist.ToolLog
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.DeviceToolSpec
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull

/** Esito dell'esecuzione di uno strumento del telefono. */
data class DeviceToolResult(val ok: Boolean, val result: JsonElement? = null, val error: String? = null) {
    companion object {
        fun ok(message: String) = DeviceToolResult(true, JsonPrimitive(message))
        fun ok(result: JsonElement) = DeviceToolResult(true, result)
        fun fail(error: String) = DeviceToolResult(false, error = error)
    }
}

/**
 * Esito della fase di preparazione (P2): prima di chiedere conferma lo
 * strumento risolve ciò che serve a far vedere all'utente l'azione VERA
 * (es. «Bob» → Bob Rossi, +33 6 …) o si ferma subito (permesso mancante,
 * contatto ambiguo) senza mostrare una scheda inutile.
 */
sealed class Prepared {
    /** Pronto: [args] arricchiti, [confirmText] da mostrare nella scheda (null = quello del server). */
    data class Ready(val args: JsonObject, val confirmText: String? = null) : Prepared()
    /** Niente da confermare: questo è già l'esito (di solito un errore strutturato). */
    data class Done(val result: DeviceToolResult) : Prepared()
}

/**
 * Uno strumento del telefono (SPEC §1.6). L'interfaccia è comune; le
 * implementazioni sono della piattaforma (intent Android in androidApp).
 */
interface DeviceTool {
    val name: String
    val description: String
    /** JSON Schema degli argomenti, annunciato al server così com'è. */
    val parameters: JsonObject
    val risk: Risk

    /** Chiede SEMPRE conferma, qualunque soglia abbia scelto l'utente (SMS, chiamate). */
    val alwaysConfirm: Boolean get() = false

    /** Fase facoltativa prima della conferma: vedi [Prepared]. Di default non fa nulla. */
    suspend fun prepare(args: JsonObject): Prepared = Prepared.Ready(args)

    suspend fun execute(args: JsonObject): DeviceToolResult

    fun spec(): DeviceToolSpec = DeviceToolSpec(name, description, parameters, risk)
}

/** Chiede all'utente il permesso di eseguire un'azione rischiosa. */
fun interface ConfirmationPrompt {
    suspend fun confirm(action: DeviceAction): Boolean

    /**
     * Come [confirm], ma l'utente può anche correggere gli argomenti (es. il
     * testo di un SMS, vedi [ConfirmEdits]). null = rifiutato; altrimenti gli
     * argomenti da eseguire. Chi non sa modificare nulla eredita questo default.
     */
    suspend fun review(action: DeviceAction): JsonObject? = if (confirm(action)) action.args else null
}

/**
 * Il Device Agent: esegue le `device_action` del server con gli strumenti
 * registrati, chiedendo conferma quando il rischio raggiunge la soglia.
 */
open class DeviceAgent(
    tools: List<DeviceTool>,
    /** Da questo rischio in su si chiede conferma. Default: medio. */
    var confirmThreshold: Risk = Risk.MEDIUM,
) {
    private val byName: Map<String, DeviceTool> = tools.associateBy { it.name }

    val tools: Collection<DeviceTool> get() = byName.values

    fun specs(): List<DeviceToolSpec> = byName.values.map { it.spec() }

    fun needsConfirmation(action: DeviceAction): Boolean {
        val tool = byName[action.name]
        return RiskPolicy.needsConfirmation(tool?.risk, action.risk, confirmThreshold, tool?.alwaysConfirm ?: false)
    }

    /**
     * [source] finisce nel log degli strumenti ([ToolLog]): `device:<nome>` per
     * le azioni chieste dal server, `local:L0`/`local:L1` per il routing locale.
     * Il tempo misurato comprende l'eventuale conferma dell'utente.
     */
    suspend fun execute(
        action: DeviceAction,
        prompt: ConfirmationPrompt? = null,
        source: String = "device:${action.name}",
    ): DeviceToolResult {
        val mark = kotlin.time.TimeSource.Monotonic.markNow()
        val r = executeChecked(action, prompt)
        ToolLog.device(action.name, source, r.ok, mark.elapsedNow().inWholeMilliseconds, r.error)
        return r
    }

    private suspend fun executeChecked(action: DeviceAction, prompt: ConfirmationPrompt?): DeviceToolResult {
        val tool = byName[action.name] ?: return DeviceToolResult.fail("strumento sconosciuto: ${action.name}")
        return try {
            // Prima si prepara (contatto risolto, permessi controllati), POI si chiede conferma:
            // la scheda deve mostrare il numero vero, non il nome detto a voce.
            val ready = when (val p = tool.prepare(action.args)) {
                is Prepared.Done -> return p.result
                is Prepared.Ready -> p
            }
            var args = ready.args
            if (needsConfirmation(action)) {
                val shown = action.copy(args = ready.args, confirmText = ready.confirmText ?: action.confirmText)
                args = prompt?.review(shown) ?: return DeviceToolResult.fail("rifiutato dall'utente")
            }
            tool.execute(args)
        } catch (e: kotlin.coroutines.cancellation.CancellationException) {
            throw e
        } catch (e: Exception) {
            DeviceToolResult.fail(e.message ?: e::class.simpleName ?: "errore")
        }
    }
}

// Piccoli aiuti per leggere gli argomenti senza ripetere i cast.
fun JsonObject.string(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull
fun JsonObject.int(key: String): Int? = (this[key] as? JsonPrimitive)?.let { it.intOrNull ?: it.contentOrNull?.toDoubleOrNull()?.toInt() }
fun JsonObject.bool(key: String): Boolean? = (this[key] as? JsonPrimitive)?.booleanOrNull
fun JsonObject.double(key: String): Double? = (this[key] as? JsonPrimitive)?.let { it.doubleOrNull ?: it.contentOrNull?.toDoubleOrNull() }
