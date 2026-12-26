// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * The person's own edits of the cash-flow layer, one type per approved write (docs/dev/eri-finance-cashflow.md, `ops_cashflow.py`,
 * `ops_goals.py`). Each builds EXACTLY the keys the finance service's validator accepts: an extra key is a 422, so a test pins the keys
 * of every operation. Money is a whole number of CENTS sent as a JSON integer (the server refuses `100.0`). The identity is never an
 * argument: the proxy signs the caller.
 */
sealed class CashflowEdit(val operation: String) {
    abstract fun toArgs(): JsonObject

    /** `role_set`: the set of roles of an account REPLACES its tags (a suggestion is never applied until the person confirms it). */
    data class RoleSet(val account: String, val roles: List<String>) : CashflowEdit("role_set") {
        override fun toArgs() = args("account" to str(account), "roles" to JsonArray(roles.map { JsonPrimitive(it) }))
    }

    data class RoleClear(val account: String) : CashflowEdit("role_clear") {
        override fun toArgs() = args("account" to str(account))
    }

    /** `pair_confirm`: two movements are one transfer between the person's own accounts (neither is income nor spending any more). */
    data class PairConfirm(val outTx: String, val inTx: String) : CashflowEdit("pair_confirm") {
        override fun toArgs() = args("out_tx" to str(outTx), "in_tx" to str(inTx))
    }

    data class PairClear(val outTx: String, val inTx: String) : CashflowEdit("pair_clear") {
        override fun toArgs() = args("out_tx" to str(outTx), "in_tx" to str(inTx))
    }

    /** `occurrence_set`: [action] is `mark_paid`, `skip`, `confirm`, `reject` or `undo`; only confirm and reject take [tx], only mark_paid an amount or a date. */
    data class OccurrenceSet(
        val sid: String,
        val due: String,
        val action: String,
        val tx: String? = null,
        val amountCents: Long? = null,
        val paidOn: String? = null,
    ) : CashflowEdit("occurrence_set") {
        override fun toArgs(): JsonObject {
            val m = linkedMapOf<String, JsonElement>("sid" to str(sid), "due" to str(due), "action" to str(action))
            if (action == "confirm" || action == "reject") tx?.let { m["tx"] = str(it) }
            if (action == "mark_paid") {
                amountCents?.let { m["amount_cents"] = int(it) }
                paidOn?.let { m["paid_on"] = str(it) }
            }
            return JsonObject(m)
        }
    }

    /** `recurring_set`: [action] is `accept`, `ignore` or `edit`; only an edit takes the other fields. */
    data class RecurringSet(
        val sid: String,
        val action: String,
        val label: String? = null,
        val amountCents: Long? = null,
        val month: Int? = null,
        val day: Int? = null,
    ) : CashflowEdit("recurring_set") {
        override fun toArgs(): JsonObject {
            val m = linkedMapOf<String, JsonElement>("sid" to str(sid), "action" to str(action))
            if (action == "edit") {
                label?.let { m["label"] = str(it) }
                amountCents?.let { m["amount_cents"] = int(it) }
                month?.let { m["month"] = int(it.toLong()) }
                day?.let { m["day"] = int(it.toLong()) }
            }
            return JsonObject(m)
        }
    }

    /** `reserve_set`: [action] is `set` (a reserve for an accepted recurring cost) or `clear`. Nothing is moved. */
    data class ReserveSet(val sid: String, val action: String) : CashflowEdit("reserve_set") {
        override fun toArgs() = args("sid" to str(sid), "action" to str(action))
    }

    /** `earmark_set`: [amountCents] of a dated reserve sits on a savings account (0 removes it). */
    data class EarmarkSet(val sid: String, val account: String, val amountCents: Long) : CashflowEdit("earmark_set") {
        override fun toArgs() = args("sid" to str(sid), "account" to str(account), "amount_cents" to int(amountCents))
    }

    /** `goal_contribution_set`: a goal's standing contribution ([kind] `per_payday` or `per_month`); 0 removes it. */
    data class GoalContributionSet(val goal: String, val amountCents: Long, val kind: String = "per_month", val recurringSid: String? = null) : CashflowEdit("goal_contribution_set") {
        override fun toArgs(): JsonObject {
            val m = linkedMapOf<String, JsonElement>("goal" to str(goal), "amount_cents" to int(amountCents), "kind" to str(kind))
            recurringSid?.let { m["recurring_sid"] = str(it) }
            return JsonObject(m)
        }
    }

    /** `debt_terms_set`: `set` (a debt the person enters by hand) or `close` (needs [id]). */
    data class DebtTermsSet(
        val action: String = "set",
        val id: String? = null,
        val label: String = "",
        val kind: String = "other",
        val aprBp: Int = 0,
        val minPaymentCents: Long = 0,
        val dueDay: Int? = null,
        val balanceCents: Long? = null,
        val recurringSid: String? = null,
    ) : CashflowEdit("debt_terms_set") {
        override fun toArgs(): JsonObject {
            if (action == "close") return args("action" to str("close"), "id" to str(id.orEmpty()))
            val m = linkedMapOf<String, JsonElement>("action" to str("set"))
            id?.let { m["id"] = str(it) }
            m["label"] = str(label)
            m["kind"] = str(kind)
            m["apr_bp"] = int(aprBp.toLong())
            m["min_payment_cents"] = int(minPaymentCents)
            dueDay?.let { m["due_day"] = int(it.toLong()) }
            balanceCents?.let { m["balance_cents"] = int(it) }
            recurringSid?.let { m["recurring_sid"] = str(it) }
            return JsonObject(m)
        }
    }

    /**
     * `allocation_set`: the targets of the CURRENT month's flexible envelopes, in whole cents. Only the envelopes that change are listed (the server ignores an unchanged one);
     * no month is sent (only the current month has a pool). Each entry is exactly `{id, target_cents}`: an extra key is a 422.
     */
    data class AllocationSet(val targets: List<Pair<String, Long>>) : CashflowEdit("allocation_set") {
        override fun toArgs() = args("targets" to JsonArray(targets.map { (id, cents) -> JsonObject(linkedMapOf("id" to str(id), "target_cents" to int(cents))) }))
    }

    /** `allocation_reduce`: take the excess out of the flexible targets in proportion, never below what is already spent. Takes no argument: the server computes the plan the person saw. */
    data object AllocationReduce : CashflowEdit("allocation_reduce") {
        override fun toArgs() = JsonObject(emptyMap())
    }

    companion object {
        private fun str(v: String): JsonElement = JsonPrimitive(v)
        private fun int(v: Long): JsonElement = JsonPrimitive(v)
        private fun args(vararg kv: Pair<String, JsonElement>): JsonObject = JsonObject(linkedMapOf(*kv))
    }
}
