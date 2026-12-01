// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import io.github.enricof64.eri.chat.ui.CodeHost
import io.github.enricof64.eri.chat.ui.InlineApprovalCard
import io.github.enricof64.eri.chatui.panel.PanelNotice
import io.github.enricof64.eri.shared.model.ApprovalCard
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/**
 * What the shared ERI Code screens ([io.github.enricof64.eri.chat.ui.CodePage]) ask of iOS (SPEC 750): a notice line instead of a toast, the
 * clipboard, links through the system, the Face ID / passcode gate before an approval, and the same approval card the chat pane draws.
 * iOS has no system back gesture (every page has its own «‹») and no approver app, so those two do nothing.
 */
internal class IosCodeHost(
    private val scope: CoroutineScope,
    private val gate: ApprovalGate?,
    private val notice: PanelNotice,
    private val openUri: (String) -> Unit,
    private val copy: (String) -> Unit,
) : CodeHost {
    override fun toast(text: String, long: Boolean) { notice.text = text }
    override fun openUrl(url: String, newTask: Boolean) { runCatching { openUri(url) } }
    override fun openHttps(url: String) { if (url.startsWith("https://")) runCatching { openUri(url) } }
    override fun copyText(label: String, text: String) { copy(text) }

    /** [ApprovalGate.unlock]: true = unlocked, false = cancelled or failed, null = the device has no lock. */
    override fun unlockThen(title: String, subtitle: String, onNoLock: () -> Unit, then: () -> Unit) {
        val g = gate ?: return onNoLock()
        scope.launch {
            when (g.unlock(title)) {
                true -> then()
                null -> onNoLock()
                false -> Unit
            }
        }
    }

    override fun openApprovalInSecondBrain(approvalId: String) {}
    @Composable override fun BackHandler(enabled: Boolean, onBack: () -> Unit) {}
    @Composable override fun <T> collect(flow: kotlinx.coroutines.flow.StateFlow<T>) = flow.collectAsState()
    @Composable override fun WhileStarted(key: Any?, attach: () -> Unit, detach: () -> Unit) {
        androidx.compose.runtime.DisposableEffect(key) {
            attach()
            onDispose { detach() }
        }
    }
    @Composable override fun InlineApproval(card: ApprovalCard, sending: Boolean, error: String?, onDecide: ((Boolean, Boolean) -> Unit)?) {
        InlineApprovalCard(card, sending, error, onDecide)
    }
}
