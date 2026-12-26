// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.staticCompositionLocalOf
import io.github.enricof64.eri.shared.model.ApprovalCard
import kotlinx.coroutines.flow.StateFlow

/**
 * What the shared ERI Code screens ([CodePage], the approval and new-project cards) need from the platform and cannot do in
 * common code: system toasts, the clipboard, opening a link, the biometric / screen-lock unlock before an approval, the system back
 * gesture, a lifecycle-aware collect, and the approval card that is still drawn by the platform app (it also lives in the chat pane).
 *
 * Android implements it (`AndroidCodeHost` in `:app-chat`, provided by `MainActivity`). iOS does not draw these screens yet: until
 * it does, [NoCodeHost] is the answer, and it never approves anything without an unlock.
 */
interface CodeHost {
    /** A short system notice; [long] for one that has to be read. */
    fun toast(text: String, long: Boolean = false)
    /** Opens [url] with the system (Android: `ACTION_VIEW`, [newTask] for a link into another app of the family). */
    fun openUrl(url: String, newTask: Boolean = false)
    /** Opens an `https://` link in the browser; anything else is ignored. */
    fun openHttps(url: String)
    fun copyText(label: String, text: String)
    /** Copies a secret (a password): where the platform can, the clip is flagged sensitive so the system does not preview or keep it. */
    fun copySecret(label: String, text: String) = copyText(label, text)
    /** Runs [then] only after the unlock (biometric or the screen lock); [onNoLock] when the device has none. */
    fun unlockThen(title: String, subtitle: String, onNoLock: () -> Unit, then: () -> Unit)
    /** Shows the approval in the approver app (Second Brain); its own message when that app is not installed. */
    fun openApprovalInSecondBrain(approvalId: String)

    /** The system back gesture (Android); iOS has none, every page has its own «‹». */
    @Composable fun BackHandler(enabled: Boolean, onBack: () -> Unit)
    /** `StateFlow.collectAsState`, lifecycle-aware where the platform has one. */
    @Composable fun <T> collect(flow: StateFlow<T>): State<T>
    /** [attach] while the screen is in front (started), [detach] when it stops or leaves. */
    @Composable fun WhileStarted(key: Any?, attach: () -> Unit, detach: () -> Unit)
    /** The approval card of the platform app (the chat pane draws the same one). */
    @Composable fun InlineApproval(card: ApprovalCard, sending: Boolean, error: String?, onDecide: ((approve: Boolean, remember: Boolean) -> Unit)?)
}

/** Safe fallback: no unlock available (so nothing is approved), no toasts, no external links. */
object NoCodeHost : CodeHost {
    override fun toast(text: String, long: Boolean) {}
    override fun openUrl(url: String, newTask: Boolean) {}
    override fun openHttps(url: String) {}
    override fun copyText(label: String, text: String) {}
    override fun unlockThen(title: String, subtitle: String, onNoLock: () -> Unit, then: () -> Unit) = onNoLock()
    override fun openApprovalInSecondBrain(approvalId: String) {}
    @Composable override fun BackHandler(enabled: Boolean, onBack: () -> Unit) {}
    @Composable override fun <T> collect(flow: StateFlow<T>): State<T> = flow.collectAsState()
    @Composable override fun WhileStarted(key: Any?, attach: () -> Unit, detach: () -> Unit) {
        DisposableEffect(key) {
            attach()
            onDispose { detach() }
        }
    }
    @Composable override fun InlineApproval(card: ApprovalCard, sending: Boolean, error: String?, onDecide: ((Boolean, Boolean) -> Unit)?) {}
}

val LocalCodeHost = staticCompositionLocalOf<CodeHost> { NoCodeHost }

@Composable
fun currentCodeHost(): CodeHost = LocalCodeHost.current
