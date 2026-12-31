// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Checkbox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.unit.dp
import androidx.compose.material3.Text
import io.github.enricof64.eri.chat.agents.SafetyUiState
import io.github.enricof64.eri.shared.safety.AUTONOMY
import io.github.enricof64.eri.shared.safety.TOOLCHAIN
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class SafetyActions(
    val onClose: () -> Unit,
    val onRetry: () -> Unit,
    val onRelaxed: (Boolean) -> Unit,
    val onTool: (String, Boolean) -> Unit,
    val onSaveHosts: (String) -> Unit,
    val onAutonomy: (String) -> Unit,
    val onGate: (Boolean) -> Unit,
)

@Composable
private fun levelLabel(level: String): String = stringResource(when (level) {
    "plan" -> Res.string.crews_level_plan
    "semi_auto" -> Res.string.crews_level_semi_auto
    "full_auto" -> Res.string.crews_level_full_auto
    else -> Res.string.crews_level_classic
})

@Composable
private fun safetyToolLabel(id: String): String = when (id) {
    "pytest" -> "pytest"
    "python_tools" -> "python -m ruff, black, mypy, unittest"
    "linters" -> "ruff, eslint, prettier, tsc"
    "js_tests" -> "vitest, jest, npm test"
    "js_scripts" -> "npm run test, build, lint, format"
    "go" -> "go test, build, vet"
    "cargo" -> "cargo test, build, check, clippy"
    "make" -> "make test, build, lint"
    "git_read" -> "git status, diff, log"
    else -> "git add, commit, stash"
}

@Composable
private fun CheckRow(label: String, on: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked = on, onCheckedChange = onChange, enabled = enabled)
        Text(label, style = BrainType.body, color = BrainTheme.colors.t1)
    }
}

@Composable
private fun SafetySection(title: String, content: @Composable () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().background(c.s1, RoundedCornerShape(Radii.field)).border(1.dp, c.line, RoundedCornerShape(Radii.field)).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(title, style = BrainType.body, color = c.t1)
        content()
    }
}

/** What Classic does without asking (brain-assist SPEC §857). The server validates and owns the shipped minimum; this sends one field at a time. */
@Composable
fun SafetyScreen(state: SafetyUiState, actions: SafetyActions, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val s = state.view.settings
    var hosts by remember(s.knownHostsExtra) { mutableStateOf(s.knownHostsExtra.joinToString("\n")) }
    LaunchedEffect(Unit) { actions.onRetry() }
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(stringResource(Res.string.safety_title), actions.onClose, subtitle = stringResource(Res.string.safety_sub))
        when {
            state.loading && !state.loaded -> Loading()
            state.error != null && !state.loaded -> ErrorBox(state.error, actions.onRetry)
            else -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(stringResource(Res.string.safety_intro), style = BrainType.bodySmall, color = c.t3)
                state.notice?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
                SafetySection(stringResource(Res.string.safety_relaxed)) {
                    CheckRow(stringResource(Res.string.safety_relaxed_label), s.relaxed, !state.busy, actions.onRelaxed)
                }
                SafetySection(stringResource(Res.string.safety_hosts)) {
                    Text(stringResource(Res.string.safety_hosts_note), style = BrainType.bodySmall, color = c.t3)
                    BasicTextField(hosts, { hosts = it }, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
                        modifier = Modifier.fillMaxWidth().background(c.s2, RoundedCornerShape(Radii.chip)).padding(10.dp))
                    BrainButton(stringResource(Res.string.safety_save), { actions.onSaveHosts(hosts) }, enabled = !state.busy)
                }
                SafetySection(stringResource(Res.string.safety_tools)) {
                    Text(stringResource(Res.string.safety_tools_note), style = BrainType.bodySmall, color = c.t3)
                    TOOLCHAIN.forEach { id -> CheckRow(safetyToolLabel(id), id in s.ownToolchain, !state.busy) { actions.onTool(id, it) } }
                }
                SafetySection(stringResource(Res.string.safety_defaults)) {
                    AUTONOMY.forEach { id -> CheckRow(levelLabel(id), s.defaultAutonomy == id, !state.busy) { if (it) actions.onAutonomy(id) } }
                    Text(stringResource(Res.string.safety_level_note), style = BrainType.bodySmall, color = c.t3)
                    CheckRow(stringResource(Res.string.safety_gate), s.humanGateDefault, !state.busy, actions.onGate)
                }
                SafetySection(stringResource(Res.string.safety_locked)) {
                    Text(stringResource(Res.string.safety_locked_note), style = BrainType.bodySmall, color = c.t3)
                    state.view.locked.hardDenies.forEach { Text("• $it", style = BrainType.bodySmall, color = c.t2) }
                }
            }
        }
    }
}
