// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.PaidAmount

/**
 * The pure rules of the composer's model picker, thinking selector and cost line on iOS (SPEC §37.3.1, §123, §197).
 * Same semantics as the web's `mem0-dashboard/js/chat/reasoning.js` and Android's `ChatModels`, with the web's two
 * refinements: switching to a model that lacks the chosen level picks the model's DEFAULT level (never silently «off»),
 * and the cost hint of the higher levels on API models.
 */
object ComposerRules {
    /** Models the person may use now: nothing unavailable is shown (no key, no budget). */
    fun usable(models: List<CodeModelInfo>): List<CodeModelInfo> =
        models.filter { it.available && it.variantOf == null }

    /** A pick kept only while the registry still offers it (usable); null = the default model. */
    fun validSelection(models: List<CodeModelInfo>, selected: String?): String? =
        selected?.takeIf { id -> models.any { it.id == id } }

    /** Thinking capabilities of whoever answers the next turn; null = a model without reasoning, or an older server. */
    fun caps(models: List<CodeModelInfo>, selected: String?, defaultModel: CodeModelInfo?, auto: ModelThinking?): ModelThinking? {
        val c = if (selected != null) models.firstOrNull { it.id == selected }?.thinking ?: ModelThinking() else defaultModel?.thinking ?: auto
        return c?.takeIf { it.supportsThinking && it.options.isNotEmpty() }
    }

    /**
     * The selector's option in force for the next message. [chosen] is what the person picked (`off`, `on`, a level) or
     * null for no choice (the server's starting option). A choice the model does not offer becomes its default level
     * (the server's rule), else `on`; never `off` unless asked.
     */
    fun option(caps: ModelThinking?, chosen: String?): String? {
        caps ?: return null
        val o = caps.options
        if (o.isEmpty()) return null
        if (chosen == null) return caps.startOption
        if (chosen in o) return chosen
        if (chosen == ModelThinking.OFF) return caps.startOption?.takeIf { it != ModelThinking.OFF } ?: o.firstOrNull { it != ModelThinking.OFF }
        caps.defaultReasoningLevel?.takeIf { it in o }?.let { return it }
        return ModelThinking.ON.takeIf { it in o } ?: o.firstOrNull { it != ModelThinking.OFF } ?: o.first()
    }

    /** What a turn sends for [option]: `thinking` and `reasoning_level` (none for a model without reasoning). */
    fun turnThinking(caps: ModelThinking?, option: String?): Pair<Boolean?, String?> = when {
        caps == null || option == null -> null to null
        option == ModelThinking.OFF -> false to null
        option == ModelThinking.ON -> true to null
        else -> true to option
    }

    /** Higher levels on an API model are billed as output tokens: the selector says so. */
    fun showCostHint(option: String?, apiModel: Boolean, caps: ModelThinking? = null): Boolean {
        if (!apiModel || option == null || option == ModelThinking.OFF || option == ModelThinking.ON) return false
        if (caps != null && caps.optionsDetail.isNotEmpty()) {
            // server-described options: every one but the first non-off one (the cheapest, in the server's order)
            return caps.options.filter { it != ModelThinking.OFF }.indexOf(option) > 0
        }
        return option in setOf("medium", "high", "xhigh", "max")      // older server: the names it used to send
    }

    /** The model answering the next turn: the pick, else the default. */
    fun answering(models: List<CodeModelInfo>, selected: String?, defaultModel: CodeModelInfo?): CodeModelInfo? =
        if (selected != null) models.firstOrNull { it.id == selected } else defaultModel

    /** A paid model used for the first time in a conversation asks the person first. */
    fun needsConfirmation(model: CodeModelInfo?, confirmed: Set<String>, key: String): Boolean = model != null && model.paid && key !in confirmed

    /** «0,012 $», «1,25 €»: as many decimals as the amount needs to be readable. */
    fun money(amount: PaidAmount, decimalComma: Boolean): String {
        val a = amount.amount
        val decimals = when { a == 0.0 -> 2; a < 0.01 -> 4; a < 1 -> 3; else -> 2 }
        var p = 1L
        repeat(decimals) { p *= 10 }
        val scaled = kotlin.math.round(a * p).toLong().let { if (it < 0) -it else it }
        val frac = (scaled % p).toString().padStart(decimals, '0')
        val symbol = when (amount.currency.uppercase()) { "USD" -> "$"; "EUR" -> "€"; "GBP" -> "£"; else -> amount.currency.uppercase() }
        return "${scaled / p}${if (decimalComma) "," else "."}$frac $symbol"
    }

    /** Where a «Condensa ora» failure came from (SPEC §34.2 error codes). */
    fun condenseFailure(code: String?): CondenseFailure = when (code) {
        "context.nothing_to_condense" -> CondenseFailure.NOTHING
        "context.busy" -> CondenseFailure.BUSY
        "history.read_only" -> CondenseFailure.READ_ONLY
        else -> CondenseFailure.FAILED
    }
}

/** Why «Condense now» did not condense; the screen says it in the person's language. */
enum class CondenseFailure { NOTHING, BUSY, READ_ONLY, FAILED }
