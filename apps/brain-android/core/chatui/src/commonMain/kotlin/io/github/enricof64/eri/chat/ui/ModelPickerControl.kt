// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.chat.code.CodeEffort
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelLocation

/**
 * The model chip with its picker (SPEC §722) for a place that has no «+» menu: ERI Code's composer, and its new-session form.
 * The very same chip, sheet, groups, descriptions, prices and «Effort» screen as ERI Chat's composer
 * ([ModelSelector] + [ModelPickerSheet]); the caller keeps what is its own (the permission mode, the planner, the costs).
 *
 * [selected] is a listed model (ERI Code always has one); a model not in [models] is named by [fallbackName] / [fallbackLocation].
 * [empty] is the row for «nothing»: hidden for an executor, «None» for a planner.
 */
@Composable
fun ModelPickerControl(
    models: List<CodeModelInfo>,
    selected: String?,
    effort: CodeEffort,
    enabled: Boolean,
    onSelectModel: (String?) -> Unit,
    onEffort: (String) -> Unit,
    empty: PickerEmpty = PickerEmpty.Hidden,
    fallbackName: String? = null,
    fallbackLocation: ModelLocation? = null,
) {
    var open by remember { mutableStateOf(false) }
    val emptyName = (empty as? PickerEmpty.Named)?.label
    ModelSelector(
        models, selected, localModel = null, defaultModel = null, enabled = enabled,
        thinkingState = pillThinkingState(effort.options, effort.option),
        onOpen = { open = true },
        fallbackName = fallbackName ?: emptyName.takeIf { selected == null },
        fallbackLocation = fallbackLocation,
    )
    if (open) {
        ModelPickerSheet(
            start = PickerScreen.MODEL, models = models, selected = selected, localModel = null, defaultModel = null,
            reasoningOptions = effort.options, reasoningOption = effort.option, reasoningRecommended = effort.recommended,
            reasoningLocked = false, secondSelected = null,
            onSelectModel = onSelectModel, onReasoningOption = onEffort, onSecondPick = {},
            onDismiss = { open = false }, empty = empty, explainUnavailable = true,
        )
    }
}
