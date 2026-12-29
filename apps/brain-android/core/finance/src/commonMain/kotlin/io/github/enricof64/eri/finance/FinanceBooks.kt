// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

// The «Categories» screen of ERI Finance: what a check of the person's own rules (and, when the operator allows it, of what they categorised by hand
// before) suggests for their movements, with Accept / Dismiss, and the categories that were applied by themselves, each with Keep / Undo
// (docs/operate/finance-learn.md). Same two steps as every screen edit: `books/prepare` freezes a revision, `books/write` applies it.
// Nothing is optimistic and nothing changes by itself: the person taps, the server answers, the list is read again.

/** `GET books/classification`. A movement is shown by its merchant label, day and amount (the server holds them, the app only reads). */
@Serializable
data class Classification(
    /** Whether the person's categorisation rules are on; while off the screen has nothing to offer. */
    @SerialName("rules_on") val rulesOn: Boolean = false,
    val learning: ClassifyLearning = ClassifyLearning(),
    @SerialName("last_run") val lastRun: ClassifyRun? = null,
    val queue: List<ClassifySuggestion> = emptyList(),
    @SerialName("auto_applied") val autoApplied: List<ClassifyAuto> = emptyList(),
)

@Serializable
data class ClassifyLearning(val on: Boolean = false, val auto: Boolean = false, val threshold: Double? = null)

@Serializable
data class ClassifyRun(val at: String = "", val days: Int = 0, val examined: Int = 0, val matched: Int = 0, val suggested: Int = 0)

@Serializable
data class ClassifySuggestion(
    @SerialName("tx_id") val txId: String,
    val category: String = "",
    val confidence: Double = 0.0,
    /** Why, in the server's words (no amounts). */
    val rationale: String = "",
    /** `rule`, `learned` or `model`. */
    val by: String = "rule",
    val day: String = "",
    val merchant: String = "",
    val cents: Long? = null,
)

@Serializable
data class ClassifyAuto(
    @SerialName("tx_id") val txId: String,
    val category: String = "",
    val confidence: Double = 0.0,
    val reason: String = "",
    val at: String = "",
    val day: String = "",
    val merchant: String = "",
    val cents: Long? = null,
)

/** What the person asked for; each is one books operation with exactly the arguments the validator accepts. */
sealed class ClassifyEdit(val operation: String) {
    abstract fun toArgs(): JsonObject

    /** `classify_run`: check the movements of the last [days] days against the rules (the model is never asked from the phone). */
    data class Run(val days: Int = RUN_DAYS) : ClassifyEdit("classify_run") {
        override fun toArgs() = buildJsonObject { put("days", JsonPrimitive(days)); put("use_model", JsonPrimitive(false)) }
    }

    data class Accept(val txId: String) : ClassifyEdit("suggestion_accept") { override fun toArgs() = tx(txId) }
    data class Dismiss(val txId: String) : ClassifyEdit("suggestion_reject") { override fun toArgs() = tx(txId) }
    data class Keep(val txId: String) : ClassifyEdit("auto_keep") { override fun toArgs() = tx(txId) }
    data class Undo(val txId: String) : ClassifyEdit("auto_undo") { override fun toArgs() = tx(txId) }

    companion object {
        const val RUN_DAYS = 90
        private fun tx(id: String) = buildJsonObject { put("tx_id", JsonPrimitive(id)) }
    }
}

/** What the last edit did, to say it once in the person's language. */
enum class ClassifyDone { RAN, ACCEPTED, DISMISSED, KEPT, UNDONE }

data class ClassifyUi(
    val view: FinanceLoad<Classification> = FinanceLoad.Loading,
    val busy: Boolean = false,
    val failure: EditFailure? = null,
    val done: ClassifyDone? = null,
)

/** `GET books/classification`; a server with the books off answers 404, which the screen shows as «not active». */
suspend fun FinanceRepository.classification(): FinanceLoad<Classification> = load("books/classification", emptyMap(), Classification.serializer())

/** One books edit in its two steps (prepare, then write with the frozen revision). [EditResult.Ok] carries nothing: the screen reads the list again. */
suspend fun FinanceRepository.booksEdit(edit: ClassifyEdit): EditResult<Unit> {
    val src = cardSource()
    val args = edit.toArgs()
    val prep = try {
        BrainJson.decodeFromString(PlanPrepared.serializer(), src.booksCall(false, edit.operation, args))
    } catch (e: CancellationException) {
        throw e
    } catch (e: FinanceException) {
        return EditResult.Failed(editFailure(e))
    } catch (e: Exception) {
        return EditResult.Failed(EditFailure.Other(FinanceReason.DECODE, "decode"))
    }
    val withRev = prep.rev?.let { JsonObject(args + ("rev" to it)) } ?: args
    return try {
        src.booksCall(true, edit.operation, withRev)
        EditResult.Ok(Unit)
    } catch (e: CancellationException) {
        throw e
    } catch (e: FinanceException) {
        EditResult.Failed(editFailure(e))
    } catch (e: Exception) {
        EditResult.Failed(EditFailure.Other(FinanceReason.UNREACHABLE, "network"))
    }
}

/** The state holder of the screen. One edit at a time; after each the list is read again (without blanking it). */
class ClassifyController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(ClassifyUi())
    val state: StateFlow<ClassifyUi> = _state.asStateFlow()
    private var job: Job? = null

    fun start() { if (_state.value.view is FinanceLoad.Loading && job == null) load() }
    fun reload() { job?.cancel(); _state.update { it.copy(view = FinanceLoad.Loading, failure = null, done = null) }; load() }
    fun stop() { job?.cancel(); job = null }
    fun dismissMessage() { _state.update { it.copy(failure = null, done = null) } }

    private fun load() {
        job?.cancel()
        job = scope.launch { val r = repo.classification(); _state.update { it.copy(view = r) } }
    }

    fun run() = apply(ClassifyEdit.Run(), ClassifyDone.RAN)
    fun accept(txId: String) = apply(ClassifyEdit.Accept(txId), ClassifyDone.ACCEPTED)
    fun dismiss(txId: String) = apply(ClassifyEdit.Dismiss(txId), ClassifyDone.DISMISSED)
    fun keep(txId: String) = apply(ClassifyEdit.Keep(txId), ClassifyDone.KEPT)
    fun undo(txId: String) = apply(ClassifyEdit.Undo(txId), ClassifyDone.UNDONE)

    private fun apply(edit: ClassifyEdit, done: ClassifyDone) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, failure = null, done = null) }
        scope.launch {
            when (val r = repo.booksEdit(edit)) {
                is EditResult.Ok -> {
                    val fresh = repo.classification()
                    _state.update { it.copy(busy = false, done = done, view = fresh) }
                }
                is EditResult.Failed -> {
                    // a stale answer means the list moved under the person: read it again so what they see is what the server holds
                    val fresh = if (r.failure == EditFailure.Stale) repo.classification() else null
                    _state.update { it.copy(busy = false, failure = r.failure, view = fresh ?: it.view) }
                }
            }
        }
    }
}
