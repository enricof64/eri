// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.proposals

import io.github.enricof64.eri.chatui.code.ApprovalGate
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.AgentProposal
import io.github.enricof64.eri.shared.history.ProposalFailure
import io.github.enricof64.eri.shared.history.ProposalRules
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the proposals screen reads and does on the server (a fake in tests and the iOS screenshots). */
interface ProposalsSource {
    /** The proposals waiting for this person, across the agents the server lets them decide for. */
    suspend fun pending(): List<AgentProposal>

    /** Approves (the server runs the frozen call as the person) or rejects; returns the stored proposal. */
    suspend fun decide(id: String, approve: Boolean): AgentProposal
}

/** The real source: the active profile. The strong-approver rule is the server's (403), the screen only words it. */
class RepositoryProposalsSource(private val repository: BrainRepository) : ProposalsSource {
    override suspend fun pending(): List<AgentProposal> = repository.agents().proposals("pending")

    override suspend fun decide(id: String, approve: Boolean): AgentProposal =
        if (approve) repository.agents().approveProposal(id) else repository.agents().rejectProposal(id)
}

data class ProposalsState(
    val loading: Boolean = true,
    val loaded: Boolean = false,
    /** The last read failed: the old list stays, with this said above it («could not load» is never «nothing waiting»). */
    val loadFailed: Boolean = false,
    val offline: Boolean = false,
    val rows: List<AgentProposal> = emptyList(),
    /** Proposal ids whose decision is in flight. */
    val busy: Set<String> = emptySet(),
    /** Proposal id -> why its last decision failed. */
    val failures: Map<String, ProposalFailure> = emptyMap(),
    /** HTTP status of a failure we have no words for (shown as a number, never as the server's English). */
    val otherStatus: Map<String, Int> = emptyMap(),
    /**
     * Why the last decision failed in a way that makes the proposal leave the list (already decided, gone): its card is
     * refreshed away, so the reason is said for the page, above the list, until the next decision.
     */
    val notice: ProposalFailure? = null,
)

/**
 * The proposals inbox (brain-assist SPEC §264, §423). Nothing here decides anything: Approve / Reject are the server's call
 * (strong approver, the person the run acted for, once only). [gate] is the device unlock in front of «Approve» (null = the
 * host unlocks itself, or there is nothing to unlock with and the server's own rule applies).
 */
class ProposalsModel(
    private val source: ProposalsSource,
    private val scope: CoroutineScope,
    private val gate: ApprovalGate? = null,
    private val unlockTitle: (AgentProposal) -> String = { it.label },
) {
    private val _state = MutableStateFlow(ProposalsState())
    val state: StateFlow<ProposalsState> = _state.asStateFlow()
    private var job: Job? = null

    fun refresh() {
        job?.cancel()
        _state.update { it.copy(loading = true) }
        job = scope.launch {
            try {
                val rows = source.pending()
                _state.update { it.copy(loading = false, loaded = true, loadFailed = false, offline = false, rows = rows,
                    failures = it.failures.filterKeys { id -> rows.any { r -> r.id == id } }) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, loadFailed = true, offline = (e as? BrainApiException)?.isNetwork ?: true) }
            }
        }
    }

    /** Approve (after the unlock, when there is a gate) or reject one proposal. A second tap while it is in flight does nothing. */
    fun decide(id: String, approve: Boolean) {
        val p = _state.value.rows.firstOrNull { it.id == id } ?: return
        if (id in _state.value.busy || !p.canDecide) return
        _state.update { it.copy(busy = it.busy + id, failures = it.failures - id, otherStatus = it.otherStatus - id, notice = null) }
        scope.launch {
            try {
                if (approve && gate != null) {
                    when (gate.unlock(unlockTitle(p))) {
                        true -> Unit
                        false -> return@launch fail(id, ProposalFailure.NotUnlocked)
                        null -> return@launch fail(id, ProposalFailure.NoLock)
                    }
                }
                val done = source.decide(id, approve)
                _state.update { s -> s.copy(busy = s.busy - id, rows = s.rows.map { if (it.id == id) done else it }) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                val f = ProposalRules.failure(e.status, e.code)
                fail(id, f, e.status)
                if (ProposalRules.refreshAfter(f)) {
                    _state.update { it.copy(notice = f) }     // the card is about to leave the list: say why where it stays
                    refresh()
                }
            } catch (e: Exception) {
                fail(id, ProposalFailure.Offline)
            }
        }
    }

    private fun fail(id: String, f: ProposalFailure, status: Int = 0) =
        _state.update { it.copy(busy = it.busy - id, failures = it.failures + (id to f), otherStatus = it.otherStatus + (id to status)) }
}
