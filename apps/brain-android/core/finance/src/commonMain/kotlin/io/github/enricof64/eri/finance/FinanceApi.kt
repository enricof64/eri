// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException

/** Why a finance read failed; the repository turns it into a screen state. */
enum class FinanceFailure { DISABLED, NOT_LINKED, NO_BANK_ACCOUNTS, NOT_FOUND, INVALID, AUTH, UNREACHABLE, TIMEOUT, SERVER }

/** A failed read. [code] is the server's stable error code (`finance.view_disabled`, ...) or `network`; [message] never carries amounts. */
class FinanceException(val failure: FinanceFailure, val code: String, message: String, cause: Throwable? = null, val status: Int = 0, val detail: String = "") : Exception(message, cause)

/** Where the screens read from: the server ([FinanceApi]) or the invented demo numbers ([FinanceDemoSource]). Reads, and the person's own sharing switch. */
interface FinanceSource {
    /** `GET /v1/finance/view/<path>?<query>`: the JSON body, or a [FinanceException]. */
    suspend fun fetch(path: String, query: Map<String, String> = emptyMap()): String

    /**
     * `PUT /v1/finance/view/household/consent {"include": bool}`: the person's OWN sharing switch (SPEC §917, §923), the only write of this
     * client. The server answers with the new `Household` (the JSON body). A source that cannot write refuses.
     */
    suspend fun setHouseholdSharing(include: Boolean): String =
        throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "this source cannot write")

    /**
     * The person's own edits of the cash-flow layer: `POST plan/prepare` (what would change, nothing written) and `POST plan/write` (with the
     * revision of the prepare). [args] is exactly what [CashflowEdit.toArgs] built; [operation] must be one of [FinanceApi.CASHFLOW_OPS].
     */
    suspend fun planCall(write: Boolean, operation: String, args: kotlinx.serialization.json.JsonObject): String =
        throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "this source cannot write")
}

/**
 * The client of `/v1/finance/view/…` on brain-assist (SPEC §900.1). GET only, and only the paths of the contract (the one write is [setHouseholdSharing]): an
 * unknown path is refused here, before it leaves the phone. With the server's switch off every route answers 404
 * `finance.view_disabled`, which is [FinanceFailure.DISABLED] (the screen shows "not active", not an error).
 */
class FinanceApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) : FinanceSource {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    override suspend fun fetch(path: String, query: Map<String, String>): String {
        if (!allowed(path)) throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "not a finance path")
        return answer {
            http.get("$baseUrl/v1/finance/view/$path") {
                bearerAuth(token)
                for ((k, v) in query) if (v.isNotEmpty()) parameter(k, v)
            }
        }
    }

    /** The one write: the body is built here and is exactly `{"include": true|false}`; the path is fixed, never taken from the caller. */
    override suspend fun setHouseholdSharing(include: Boolean): String = answer {
        http.put("$baseUrl/v1/finance/view/$HOUSEHOLD_CONSENT_PATH") {
            bearerAuth(token)
            contentType(ContentType.Application.Json)
            setBody("""{"include":$include}""")
        }
    }

    /** The two plan calls. The body is exactly `{operation, args}` (the proxy refuses any other key) and the operation is checked here first. */
    override suspend fun planCall(write: Boolean, operation: String, args: kotlinx.serialization.json.JsonObject): String {
        if (operation !in CASHFLOW_OPS) throw FinanceException(FinanceFailure.INVALID, "finance.invalid", "not a cash-flow operation")
        val body = kotlinx.serialization.json.buildJsonObject {
            put("operation", kotlinx.serialization.json.JsonPrimitive(operation))
            put("args", args)
        }
        return answer {
            http.post("$baseUrl/v1/finance/view/plan/${if (write) "write" else "prepare"}") {
                bearerAuth(token)
                contentType(ContentType.Application.Json)
                setBody(body.toString())
            }
        }
    }

    private suspend fun answer(call: suspend () -> io.ktor.client.statement.HttpResponse): String {
        val resp = try {
            call()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw FinanceException(FinanceFailure.UNREACHABLE, "network", e::class.simpleName ?: "network error", e)
        }
        val text = try {
            resp.bodyAsText()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw FinanceException(FinanceFailure.UNREACHABLE, "network", e::class.simpleName ?: "network error", e)
        }
        if (resp.status.isSuccess()) return text
        val err = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
        val code = err?.code.orEmpty()
        // A 422 carries the validator's own words (field names, never a value): the edit screens show them. Every other message stays generic.
        val message = if (resp.status.value == 422 && !err?.message.isNullOrBlank()) err?.message.orEmpty().take(200) else "finance request failed (${resp.status.value})"
        throw FinanceException(failureOf(resp.status.value, code), code.ifBlank { "http_${resp.status.value}" }, message, status = resp.status.value, detail = err?.message.orEmpty().take(200))
    }

    companion object {
        const val HOUSEHOLD_CONSENT_PATH = "household/consent"

        /** The cash-flow edits a screen may ask for: the same list as the proxy's `CASHFLOW_OPS` (it refuses anything else with 422). */
        val CASHFLOW_OPS: Set<String> = setOf(
            "role_set", "role_clear", "income_confirm", "income_clear", "pair_confirm", "pair_clear", "occurrence_set", "recurring_set",
            "reserve_set", "earmark_set", "goal_contribution_set", "debt_terms_set", "allocation_set", "allocation_reduce",
        )

        /** True for a path of the contract; an account id made only of dots (`.`, `..`) is refused so it can never climb a level. */
        fun allowed(path: String): Boolean {
            if (!PATH_RX.matches(path)) return false
            val parts = path.split('/')
            return parts.size != 3 || !parts[1].all { it == '.' }
        }

        /** The contract's GET paths and nothing else (the account id is a plain token, so it needs no escaping). */
        val PATH_RX = Regex(
            "^(status|overview|net-worth|allocation|accounts|movers|goals|cashflow|categories|sankey|recurring|budget|attention|household|household/split|assets|liabilities|envelopes|" +
                "cashflow/(status|period|roles|transfers|recurring|occurrences|reserves|spendable|forecast|allocation|report)|" +
                "accounts/[A-Za-z0-9_.\\-]{1,100}/(investment|bank))$",
        )

        /** The server's codes (SPEC §900.1) first, then the plain HTTP status. */
        fun failureOf(status: Int, code: String): FinanceFailure = when (code) {
            "finance.view_disabled", "finance.asset_disabled" -> FinanceFailure.DISABLED
            "finance.not_linked" -> FinanceFailure.NOT_LINKED
            "finance.no_bank_accounts" -> FinanceFailure.NO_BANK_ACCOUNTS
            "finance.not_found" -> FinanceFailure.NOT_FOUND
            "finance.invalid" -> FinanceFailure.INVALID
            "finance.timeout" -> FinanceFailure.TIMEOUT
            "finance.unavailable", "finance.provider_error" -> FinanceFailure.SERVER
            else -> when (status) {
                401, 403 -> FinanceFailure.AUTH
                404 -> FinanceFailure.NOT_FOUND
                408, 504 -> FinanceFailure.TIMEOUT
                422 -> FinanceFailure.INVALID
                else -> FinanceFailure.SERVER
            }
        }
    }
}
