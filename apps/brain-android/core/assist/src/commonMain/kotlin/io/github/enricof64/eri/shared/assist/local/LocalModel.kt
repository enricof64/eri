// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.DeviceToolSpec
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject

/**
 * Il modello sul telefono (livello 1, SPEC §4.B). L'interfaccia è comune;
 * l'implementazione Android usa LiteRT-LM con Gemma (androidApp/assist/local).
 * L'uscita è sempre JSON vincolato a uno schema ([LocalPrompt.schema]): il
 * modello non «chiacchiera», sceglie fra strumento, risposta o rimando su.
 */
interface LocalModel {
    /** File presente e verificato: il modello si può caricare (non vuol dire che sia già in memoria). */
    val ready: Boolean

    /** Una generazione, con l'uscita vincolata a [LocalModelRequest.jsonSchema]. */
    suspend fun generate(request: LocalModelRequest): String
}

data class LocalModelRequest(
    val system: String,
    val user: String,
    /** JSON Schema dell'uscita (decodifica vincolata di LiteRT-LM). */
    val jsonSchema: String,
    val maxTokens: Int = 200,
)

/** Cosa ha deciso il modello locale. */
sealed class LocalModelReply {
    abstract val confidence: Double

    data class ToolCall(val name: String, val args: JsonObject, val say: String?, override val confidence: Double) : LocalModelReply()
    data class Answer(val text: String, override val confidence: Double) : LocalModelReply()
    data class Escalate(val why: String?, override val confidence: Double = 1.0) : LocalModelReply()
    /** Uscita non leggibile o strumento inesistente: si tratta come un rimando su. */
    data class Invalid(val raw: String, val problem: String) : LocalModelReply() {
        override val confidence: Double get() = 0.0
    }

    companion object {
        /**
         * Lettura tollerante: prende il primo oggetto JSON nel testo (alcuni
         * modelli aggiungono ```json o una frase), controlla che lo strumento
         * esista fra quelli annunciati.
         */
        fun parse(raw: String, toolNames: Set<String>): LocalModelReply {
            val start = raw.indexOf('{')
            val end = raw.lastIndexOf('}')
            if (start < 0 || end <= start) return Invalid(raw, "nessun oggetto JSON")
            val obj = try {
                BrainJson.parseToJsonElement(raw.substring(start, end + 1)).jsonObject
            } catch (e: Exception) {
                return Invalid(raw, "JSON non valido: ${e.message}")
            }
            fun str(k: String) = (obj[k] as? JsonPrimitive)?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() }
            // «high/medium/low» (lo schema di oggi) o un numero 0-1 (tollerato).
            val c = obj["confidence"] as? JsonPrimitive
            val confidence = (
                c?.doubleOrNull ?: when (c?.contentOrNull?.lowercase()) {
                    "high", "alta" -> 0.9
                    "medium", "media" -> 0.6
                    "low", "bassa" -> 0.3
                    else -> 0.5
                }
                ).coerceIn(0.0, 1.0)
            return when (str("kind")) {
                "tool" -> {
                    val name = str("tool") ?: return Invalid(raw, "tool mancante")
                    if (name !in toolNames) return Invalid(raw, "strumento sconosciuto: $name")
                    val args = (obj["args"] as? JsonObject) ?: JsonObject(emptyMap())
                    ToolCall(name, args, str("say"), confidence)
                }
                "answer" -> {
                    val text = str("say") ?: str("text") ?: return Invalid(raw, "risposta vuota")
                    Answer(text, confidence)
                }
                "escalate" -> Escalate(str("say") ?: str("reason"), confidence)
                else -> Invalid(raw, "kind sconosciuto")
            }
        }
    }
}

/**
 * Il prompt del modello locale. Corto di proposito: Gemma E2B sul telefono fa
 * ~500 token/s di prefill su CPU (3.800 su GPU, scheda del modello): ogni 500
 * token di istruzioni sono un secondo in più su CPU.
 */
object LocalPrompt {

    fun schema(toolNames: List<String>): String = BrainJson.encodeToString(
        JsonElement.serializer(),
        buildJsonObject {
            put("type", "object")
            putJsonObject("properties") {
                putJsonObject("kind") { put("type", "string"); putJsonArray("enum") { add("tool"); add("answer"); add("escalate") } }
                putJsonObject("tool") { put("type", "string"); putJsonArray("enum") { toolNames.forEach { add(it) } } }
                putJsonObject("args") { put("type", "object") }
                putJsonObject("say") { put("type", "string") }
                // Not a number: on the emulator a small model constrained to "number" wrote
                // 0.99999… until it ran out of tokens (2026-10-06). Three values cost 1-2 tokens.
                putJsonObject("confidence") { put("type", "string"); putJsonArray("enum") { add("high"); add("medium"); add("low") } }
            }
            putJsonArray("required") { add("kind"); add("confidence") }
        },
    )

    fun system(tools: List<DeviceToolSpec>, online: Boolean): String = buildString {
        appendLine("You are ERI, the assistant on the speaker's phone. Reply ONLY with a JSON object.")
        appendLine("- A command for the phone → {\"kind\":\"tool\",\"tool\":name,\"args\":{…},\"say\":short confirmation,\"confidence\":high|medium|low}.")
        appendLine("- A simple general question, no personal data → {\"kind\":\"answer\",\"say\":answer in 1-2 sentences,\"confidence\":high|medium|low}.")
        if (online) {
            appendLine("- If it needs memories, people, documents, home, web, news, weather, or you are not sure → {\"kind\":\"escalate\",\"confidence\":\"high\"}.")
        } else {
            appendLine("- You have no server but you do have the phone tools below: weather, time and date, calendar, contacts, notifications, battery and network, alarms, timers, calls, SMS, apps. If a tool can answer, use it: never say you have no access.")
            appendLine("- Only if it needs memories, journal, documents, home (lights, thermostat), web or news → {\"kind\":\"escalate\",\"confidence\":\"high\"}.")
            appendLine("- Relative dates (\"tomorrow\", \"Friday\"): compute them from the message's local time.")
        }
        appendLine("Answer in the language the speaker uses (Italian, French or English). ISO-8601 times without an offset = Europe/Paris.")
        appendLine("Tools:")
        for (t in tools) {
            append("- ").append(t.name).append(": ").append(t.description)
            val props = t.parameters["properties"] as? JsonObject
            if (props != null && props.isNotEmpty()) {
                append(" args ")
                append(props.entries.joinToString(", ", "{", "}") { (k, v) -> "$k:${typeOf(v)}" })
            }
            appendLine()
        }
    }

    fun user(text: String, localTime: String?): String =
        if (localTime != null) "[local time $localTime]\n$text" else text

    private fun typeOf(v: JsonElement): String {
        val o = v as? JsonObject ?: return "any"
        val enum = o["enum"]
        if (enum != null) return enum.toString().replace("\"", "")
        return (o["type"] as? JsonPrimitive)?.contentOrNull ?: "any"
    }
}
