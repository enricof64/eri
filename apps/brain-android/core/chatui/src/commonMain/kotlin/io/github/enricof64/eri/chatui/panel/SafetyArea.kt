// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.agents.SafetyViewModel
import io.github.enricof64.eri.chat.data.ApiSafetySource
import io.github.enricof64.eri.chat.ui.SafetyActions
import io.github.enricof64.eri.chat.ui.SafetyScreen
import io.github.enricof64.eri.chatui.rememberChatErrorTexts
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.safety_empty
import io.github.enricof64.eri.chatui.resources.safety_empty
import io.github.enricof64.eri.chatui.resources.safety_entry
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.cancel
import org.jetbrains.compose.resources.stringResource

/**
 * «Safety» (brain-assist SPEC §857): what ERI Code does without asking, the same screen and view model Android reaches from the
 * list's menu (`ChatHome`), over [PanelBackend.repository]. Registered by `ChatFull` as an extra tile, so the standard six keep their order.
 * A backend without a repository (the fixture) has nothing to read: the page says so.
 */
class SafetyArea : PanelArea {
    override val id: String get() = PanelRegistry.SAFETY
    override val icon: ImageVector get() = Icons.Rounded.Lock

    @Composable
    override fun label(): String = stringResource(Res.string.safety_entry)

    @Composable
    override fun Page(ctx: PanelContext) {
        val repository = ctx.backend.repository
        if (repository == null) {
            Column(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
                PanelPageHeader(stringResource(Res.string.safety_entry), ctx.close)
                Text(stringResource(Res.string.safety_empty), style = BrainType.body, color = BrainTheme.colors.t3, modifier = Modifier.padding(Space.xl))
            }
            return
        }
        val errors = rememberChatErrorTexts()
        val errorsNow by rememberUpdatedState(errors)
        val vm = remember(repository) { SafetyViewModel(ApiSafetySource(repository)) { e -> errorsNow.text(e) } }
        DisposableEffect(vm) { onDispose { vm.viewModelScope.cancel() } }
        val state by vm.state.collectAsState()
        SafetyScreen(
            state,
            SafetyActions(
                onClose = ctx.close, onRetry = vm::refresh, onRelaxed = vm::setRelaxed, onTool = vm::setTool,
                onSaveHosts = { text -> vm.saveHosts(text) {} }, onAutonomy = vm::setAutonomy, onGate = vm::setGateDefault,
            ),
        )
    }
}
