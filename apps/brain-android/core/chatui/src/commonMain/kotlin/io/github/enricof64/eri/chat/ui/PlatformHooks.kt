// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.rememberCoroutineScope
import io.github.enricof64.eri.chatui.code.ApprovalGate
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/**
 * A short notice over the screen (Android: a `Toast`, [long] = `LENGTH_LONG`). iOS has no such primitive and none of its
 * screens asks for one yet, so there it is a no-op (SPEC 513).
 */
@Composable
expect fun rememberToast(): (message: String, long: Boolean) -> Unit

/** The device-owner check in front of an «Approve», with [subtitle] under the title (Android: biometric or screen lock; iOS: Face ID / passcode). */
@Composable
expect fun rememberApprovalGateFactory(): (subtitle: String) -> ApprovalGate

/**
 * Approve only after the unlock, like Second Brain's approvals: [then] runs once the person unlocked; a phone with no lock
 * shows [noLock] and does nothing; a refused or cancelled unlock does nothing.
 */
@Composable
fun rememberUnlockThen(): (title: String, subtitle: String, noLock: String, then: () -> Unit) -> Unit {
    val host = LocalUnlockThen.current
    val gate = rememberApprovalGateFactory()
    val toast = rememberToast()
    val scope = rememberCoroutineScope()
    return host ?: { title, subtitle, noLock, then ->
        scope.launch {
            when (gate(subtitle).unlock(title)) {
                true -> then()
                null -> toast(noLock, true)
                false -> Unit
            }
        }
    }
}

/**
 * A host that keeps the unlock somewhere else (ERI Chat on iOS: the controller, which also says «no lock» / «refused» in a line
 * over the composer) provides it here; the approval cards then call it instead of [rememberApprovalGateFactory]. Null = the card's own.
 */
val LocalUnlockThen = androidx.compose.runtime.staticCompositionLocalOf<((title: String, subtitle: String, noLock: String, then: () -> Unit) -> Unit)?> { null }

/** [epochMillis] as the local time of day, «HH:mm». */
expect fun clockText(epochMillis: Long): String

/** The device language code (`it`, `en`…) the strings written in Kotlin (approval cards, progress list) speak. */
expect fun deviceLanguage(): String

/** Keeps the screen on while this is in the composition (a voice chat in progress). */
@Composable
expect fun KeepScreenOn()

/** The platform's back gesture while this is in the composition (Android: the system back; iOS has none, every page has its own «‹»). */
@Composable
expect fun PlatformBackHandler(onBack: () -> Unit)

/** `StateFlow.collectAsState`, stopped while the screen is not in front where the platform has a lifecycle (Android). SPEC 515. */
@Composable
expect fun <T> StateFlow<T>.collectLifecycle(): State<T>

/** [onStart] each time the screen comes to the front (and now, if it is), [onStop] when it goes to the back or leaves the composition (SPEC 515). */
@Composable
expect fun LifecycleStartedEffect(key: Any?, onStart: () -> Unit, onStop: () -> Unit)

/** [onResume] each time the screen is resumed (SPEC 515). */
@Composable
expect fun LifecycleResumedEffect(onResume: () -> Unit)

/** True where dragging the message list should put the keyboard away so the conversation can be read full screen (iOS; Android keeps its own behaviour). */
expect fun dismissKeyboardOnListDrag(): Boolean
