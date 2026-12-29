// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/** The demo of the «Categories» screen: invented merchants and amounts, a small state machine so a demo tap shows on the next read. Nothing leaves the process. */
class FinanceDemoBooks {
    private var queue = mutableListOf(
        ClassifySuggestion("demo-tx-01", "Groceries", 0.875, "3 of 3 earlier corrections", "learned", "2026-10-09", "Nova Market", -2399),
        ClassifySuggestion("demo-tx-02", "Eating out", 0.62, "words in common with earlier movements", "learned", "2026-10-08", "Luna Cafe", -640),
        ClassifySuggestion("demo-tx-03", "Transport", 0.5, "1 of 1 earlier corrections", "learned", "2026-10-06", "Example Rail", -1850),
    )
    private var auto = mutableListOf(
        ClassifyAuto("demo-tx-04", "Eating out", 0.97, "5 of 5 earlier corrections", "2026-10-10", "2026-10-07", "Luna Cafe", -450),
    )
    private var ran = 0

    fun body(): String = BrainJson.encodeToString(
        Classification.serializer(),
        Classification(
            rulesOn = true, learning = ClassifyLearning(on = true, auto = true, threshold = 0.95),
            lastRun = ClassifyRun("2026-10-10T08:00:00+00:00", 90, 120 + ran, 96, queue.size), queue = queue.toList(), autoApplied = auto.toList(),
        ),
    )

    fun call(write: Boolean, operation: String, args: JsonObject): String {
        if (operation !in FinanceApi.BOOKS_OPS) throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "not a books operation")
        if (!write) return """{"operation":"$operation","rev":"demo-rev","preview":"Demo: nothing is sent anywhere."}"""
        val tx = args["tx_id"]?.jsonPrimitive?.contentOrNull
        when (operation) {
            "classify_run" -> ran++
            "suggestion_accept", "suggestion_reject" -> queue = queue.filter { it.txId != tx }.toMutableList()
            "auto_keep", "auto_undo" -> auto = auto.filter { it.txId != tx }.toMutableList()
        }
        return """{"ok":true}"""
    }
}
