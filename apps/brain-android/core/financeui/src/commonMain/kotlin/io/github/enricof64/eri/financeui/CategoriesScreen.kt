// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import io.github.enricof64.eri.finance.Classification
import io.github.enricof64.eri.finance.ClassifyAuto
import io.github.enricof64.eri.finance.ClassifyController
import io.github.enricof64.eri.finance.ClassifyDone
import io.github.enricof64.eri.finance.ClassifySuggestion
import io.github.enricof64.eri.finance.EditFailure
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** Text helpers of the screen, pure so a test can pin them. */
internal object CategoriesText {
    /** The confidence as a whole percent, clamped to 0..100. */
    fun percent(confidence: Double): Int = (confidence * 100).toInt().coerceIn(0, 100)

    /** `2026-10-09` from an ISO day or timestamp; empty when there is none. */
    fun day(iso: String): String = iso.take(10).takeIf { it.length == 10 }.orEmpty()
}

/**
 * The «Categories» screen, full screen over the shell (opened from Settings): the suggestions of a check of the person's own movements, each with
 * Accept / Dismiss, and the categories applied by themselves, each with Keep / Undo. Every tap is an edit of the person's own books in two steps
 * (prepare, write); the list is read again after it. [editable] = the server lets the app write (`app_writes`): without it the screen only reads.
 */
@Composable
internal fun CategoriesScreen(controller: ClassifyController, editable: Boolean, currency: String, close: () -> Unit) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
        Column(
            Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.sm),
            verticalArrangement = Arrangement.spacedBy(Space.cardGap),
        ) {
            TextButton(close) { Text(stringResource(Res.string.back), style = BrainType.label, color = BrainTheme.colors.t2) }
            Text(stringResource(Res.string.cls_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1, modifier = Modifier.semantics { heading() })
            MessageCard(ui.done, ui.failure, controller)
            LoadBox(ui.view, onRetry = controller::reload) { v: Classification ->
                if (!v.rulesOn) {
                    BrainCard { Text(stringResource(Res.string.cls_rules_off), style = BrainType.bodySmall, color = BrainTheme.colors.t2) }
                } else {
                    IntroCard(v, editable, ui.busy, controller)
                    if (v.queue.isEmpty()) Text(stringResource(Res.string.cls_queue_empty), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                    else Text(stringResource(Res.string.cls_queue), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                    v.queue.forEach { SuggestionCard(it, editable, ui.busy, currency, controller) }
                    if (v.autoApplied.isNotEmpty()) {
                        Text(stringResource(Res.string.cls_auto), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
                        Text(stringResource(Res.string.cls_auto_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
                    }
                    v.autoApplied.forEach { AutoCard(it, editable, ui.busy, currency, controller) }
                }
            }
        }
    }
}

@Composable
private fun MessageCard(done: ClassifyDone?, failure: EditFailure?, controller: ClassifyController) {
    val c = BrainTheme.colors
    val text = when {
        failure != null -> when (failure) {
            EditFailure.Stale -> stringResource(Res.string.cls_fail_stale)
            EditFailure.NeedsCard -> stringResource(Res.string.cls_fail_needs_card)
            EditFailure.Off -> stringResource(Res.string.cls_fail_off)
            is EditFailure.Invalid -> stringResource(Res.string.cls_fail_invalid)
            is EditFailure.Other -> stringResource(Res.string.cls_fail_other)
        }
        done != null -> stringResource(when (done) {
            ClassifyDone.RAN -> Res.string.cls_done_ran
            ClassifyDone.ACCEPTED -> Res.string.cls_done_accepted
            ClassifyDone.DISMISSED -> Res.string.cls_done_dismissed
            ClassifyDone.KEPT -> Res.string.cls_done_kept
            ClassifyDone.UNDONE -> Res.string.cls_done_undone
        })
        else -> return
    }
    BrainCard {
        Text(text, style = BrainType.bodySmall, color = if (failure != null) c.amber else c.t2)
        TextButton(controller::dismissMessage) { Text(stringResource(Res.string.cls_dismiss_msg)) }
    }
}

@Composable
private fun IntroCard(v: Classification, editable: Boolean, busy: Boolean, controller: ClassifyController) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.cls_intro), style = BrainType.bodySmall, color = c.t2)
        if (v.learning.on) Text(stringResource(Res.string.cls_learning_on), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        v.lastRun?.let { r ->
            Text(stringResource(Res.string.cls_last_run, CategoriesText.day(r.at).ifBlank { "-" }, r.examined, r.suggested), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
        }
        if (editable) Button({ controller.run() }, enabled = !busy, modifier = Modifier.padding(top = Space.sm)) { Text(stringResource(Res.string.cls_run)) }
    }
}

@Composable
private fun MovementLine(day: String, merchant: String, cents: Long?, currency: String) {
    val c = BrainTheme.colors
    val style = rememberNumberStyle()
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Text(merchant.ifBlank { stringResource(Res.string.cls_unknown_merchant) }, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
        cents?.let { Text(FinanceFormat.money(it.centsToUnits(), currency, style, cents = it % 100L != 0L), style = BrainType.body, color = c.t2) }
    }
    CategoriesText.day(day).takeIf { it.isNotEmpty() }?.let { Text(it, style = BrainType.meta, color = c.t3) }
}

@Composable
private fun SuggestionCard(s: ClassifySuggestion, editable: Boolean, busy: Boolean, currency: String, controller: ClassifyController) {
    val c = BrainTheme.colors
    BrainCard {
        MovementLine(s.day, s.merchant, s.cents, currency)
        Text(stringResource(Res.string.cls_suggest, s.category, CategoriesText.percent(s.confidence).toString() + "%"), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(top = Space.xs))
        if (s.rationale.isNotBlank()) Text(s.rationale, style = BrainType.meta, color = c.t3)
        if (editable) Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
            Button({ controller.accept(s.txId) }, enabled = !busy) { Text(stringResource(Res.string.cls_accept)) }
            OutlinedButton({ controller.dismiss(s.txId) }, enabled = !busy) { Text(stringResource(Res.string.cls_dismiss)) }
        }
    }
}

@Composable
private fun AutoCard(a: ClassifyAuto, editable: Boolean, busy: Boolean, currency: String, controller: ClassifyController) {
    val c = BrainTheme.colors
    BrainCard {
        MovementLine(a.day, a.merchant, a.cents, currency)
        Text(stringResource(Res.string.cls_applied, a.category), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(top = Space.xs))
        if (a.reason.isNotBlank()) Text(a.reason, style = BrainType.meta, color = c.t3)
        if (editable) Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
            Button({ controller.keep(a.txId) }, enabled = !busy) { Text(stringResource(Res.string.cls_keep)) }
            OutlinedButton({ controller.undo(a.txId) }, enabled = !busy) { Text(stringResource(Res.string.cls_undo)) }
        }
    }
}
