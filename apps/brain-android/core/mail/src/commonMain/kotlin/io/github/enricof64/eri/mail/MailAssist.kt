// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** The states of one AI request (compose and reading screens). The text is only ever a proposal: nothing here sends or stores mail. */
sealed interface AssistState {
    data object Idle : AssistState
    data class Loading(val request: AssistRequest) : AssistState
    data class Result(val request: AssistRequest, val text: String, val subject: String?, val language: String) : AssistState
    /** [unavailable]: the server has no assist (flag off, model busy): the screens say so and offer a retry; any other error is a plain failure. */
    data class Failed(val request: AssistRequest, val error: MailError, val unavailable: Boolean) : AssistState
}

/**
 * The state machine behind «Draft a reply», «Improve my text» and «Summarise this thread». One request at a time: a new one cancels the
 * running one, so an old answer can never land on top of a newer question. [enabled] comes from the server's features (`assist_draft`):
 * when off, [run] does nothing and the screens do not draw the buttons.
 */
class AssistController(private val backend: MailBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow<AssistState>(AssistState.Idle)
    val state: StateFlow<AssistState> = _state.asStateFlow()
    private var job: Job? = null

    fun run(req: AssistRequest) {
        job?.cancel()
        _state.value = AssistState.Loading(req)
        job = scope.launch {
            _state.value = try {
                val r = backend.assistDraft(req)
                if (r.text.isBlank()) AssistState.Failed(req, MailError(MailErrorKind.SERVER, "mail.assist_unavailable"), unavailable = true)
                else AssistState.Result(req, r.text.trim(), r.subject?.takeIf { it.isNotBlank() }, r.language)
            } catch (e: MailError) {
                AssistState.Failed(req, e, unavailable = e.code == "mail.assist_unavailable" || e.code == "assist_unavailable" || e.kind == MailErrorKind.NOT_FOUND)
            }
        }
    }

    /** The same question again (Regenerate / Retry). */
    fun regenerate() {
        when (val s = _state.value) {
            is AssistState.Result -> run(s.request)
            is AssistState.Failed -> run(s.request)
            else -> Unit
        }
    }

    fun dismiss() { job?.cancel(); _state.value = AssistState.Idle }
}

/** What to pre-fill the assist dialog with, and the presets of the contract (a preset is only a ready-made instruction). */
enum class AssistPreset(val instruction: String) {
    ACCEPT("Accept politely."), DECLINE("Decline politely."), ASK_DETAILS("Ask for the missing details."), THANKS("Say thank you."),
}

enum class RewriteKind(val instruction: String) {
    FIX("Fix spelling and grammar, change nothing else."), SHORTEN("Make it shorter."), FORMAL("Make it more formal."), FRIENDLY("Make it friendlier."),
}
