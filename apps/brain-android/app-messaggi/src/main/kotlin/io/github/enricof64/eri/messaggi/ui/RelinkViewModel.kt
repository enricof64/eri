// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.shared.model.BridgeRelinkStep
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** Why a step failed, mapped from the server's stable `relink.*` codes (never from any text). */
enum class RelinkProblem {
    Network, WrongEmoji, CancelledOnPhone, Timeout, PhoneNotResponding, NoDevices, PhoneInactive,
    AccountCantPair, CookiesMissing, CookiesUnreadable, BridgeUnavailable, Other,
}

fun relinkProblemFor(code: String?, network: Boolean = false): RelinkProblem = when {
    network -> RelinkProblem.Network
    code == "relink.wrong_emoji" -> RelinkProblem.WrongEmoji
    code == "relink.cancelled_on_phone" -> RelinkProblem.CancelledOnPhone
    code == "relink.timeout" || code == "relink.cancelled" -> RelinkProblem.Timeout
    code == "relink.phone_not_responding" -> RelinkProblem.PhoneNotResponding
    code == "relink.no_devices" || code == "relink.phone_not_found" -> RelinkProblem.NoDevices
    code == "relink.phone_inactive" -> RelinkProblem.PhoneInactive
    code == "relink.account_cant_pair" -> RelinkProblem.AccountCantPair
    code == "relink.cookies_missing" -> RelinkProblem.CookiesMissing
    code == "relink.cookies_unreadable" -> RelinkProblem.CookiesUnreadable
    code == "relink.not_configured" || code == "relink.bridge_unreachable" || code == "relink.bridge_error" -> RelinkProblem.BridgeUnavailable
    else -> RelinkProblem.Other
}

/** The screen for a server step that needs no further call (`cookies` -> sign in); null otherwise.
 * Pure, so a test can pin it: the 18/11 spinner bug was a response that never reached this mapping. */
fun relinkUiFor(step: BridgeRelinkStep): RelinkUi? = when (step.step) {
    "cookies" -> RelinkUi.SignIn(step.loginUrl)
    "done" -> RelinkUi.Done
    else -> null
}

sealed interface RelinkUi {
    data object Starting : RelinkUi

    /** Sign in to Google (WebView at [loginUrl]) or paste cookies; [problem] is the last
     * recoverable failure (the flow is still alive on the server). */
    data class SignIn(val loginUrl: String, val problem: RelinkProblem? = null) : RelinkUi
    data object Sending : RelinkUi
    data class Emoji(val emoji: String) : RelinkUi
    data object Done : RelinkUi
    data class Failed(val problem: RelinkProblem) : RelinkUi
}

/** Drives the relay: start -> (cookies ->) emoji -> done. Cookie values only ever pass through
 * [submitCookies]'s argument: no state, log or exception here holds them. */
class RelinkViewModel(private val app: MessaggiContainer) : ViewModel() {
    private val _ui = MutableStateFlow<RelinkUi>(RelinkUi.Starting)
    val ui: StateFlow<RelinkUi> = _ui.asStateFlow()
    private var flow: String? = null
    private var job: Job? = null

    /** Called when the screen is entered (and by «Riprova»); an earlier flow is abandoned server-side. */
    fun start() {
        job?.cancel()
        _ui.value = RelinkUi.Starting
        job = viewModelScope.launch { drive { app.repository.api().bridgeRelinkStart() } }
    }

    /** [raw]: the WebView's `Cookie` header, or what the owner pasted. */
    fun submitCookies(raw: String) {
        val f = flow ?: return start()
        job?.cancel()
        _ui.value = RelinkUi.Sending
        job = viewModelScope.launch { drive(recoverableInSignIn = true) { app.repository.api().bridgeRelinkCookies(f, raw) } }
    }

    private var lastLoginUrl = ""

    private suspend fun drive(recoverableInSignIn: Boolean = false, call: suspend () -> BridgeRelinkStep) {
        try {
            handle(call())
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            val p = relinkProblemFor(e.code, e.isNetwork)
            // A bad/missing cookie set leaves the server flow alive: let the owner try again.
            _ui.value = if (recoverableInSignIn && (p == RelinkProblem.CookiesMissing || p == RelinkProblem.CookiesUnreadable)) {
                RelinkUi.SignIn(lastLoginUrl, p)
            } else {
                RelinkUi.Failed(p)
            }
        } catch (e: Exception) {
            _ui.value = RelinkUi.Failed(RelinkProblem.Other)
        }
    }

    private suspend fun handle(step: BridgeRelinkStep) {
        if (step.flow.isNotEmpty()) flow = step.flow
        when (step.step) {
            "cookies" -> { lastLoginUrl = step.loginUrl; _ui.value = RelinkUi.SignIn(step.loginUrl) }
            "emoji", "pending" -> {
                if (step.emoji.isNotEmpty()) _ui.value = RelinkUi.Emoji(step.emoji)
                val f = flow ?: return
                // Re-poll until the owner taps (each call is a long poll of <= 80 s on the server).
                handle(app.repository.api().bridgeRelinkWait(f))
            }
            "done" -> { flow = null; _ui.value = RelinkUi.Done }
            else -> _ui.value = RelinkUi.Failed(RelinkProblem.Other)
        }
    }

    /** Leaving the screen (back, Fine, system back) abandons the bridge's pending login and
     * resets, so the next «Ricollega» starts clean instead of showing a stale Done/Failed. This
     * ViewModel lives as long as the activity, NOT the overlay: [onCleared] is not enough. */
    fun leave() {
        job?.cancel()
        val f = flow
        flow = null
        _ui.value = RelinkUi.Starting
        if (f != null) app.scope.launch { runCatching { app.repository.api().bridgeRelinkCancel(f) } }
    }
}

private val REQUIRED_GOOGLE_COOKIES = listOf("SID", "OSID", "SAPISID")

/** True once [header] (a `Cookie:` string) holds the cookies without which the relay would only
 * get a 422: until then the WebView stays open and the jar is NOT cleared (an early
 * `messages.google.com` page must not cost the owner a second sign-in). Whole-name match: `SID`
 * is not `APISID` nor `__Secure-1PSID`. */
fun hasRequiredGoogleCookies(header: String): Boolean {
    val names = header.split(';').map { it.substringBefore('=').trim() }.toSet()
    return REQUIRED_GOOGLE_COOKIES.all { it in names }
}
