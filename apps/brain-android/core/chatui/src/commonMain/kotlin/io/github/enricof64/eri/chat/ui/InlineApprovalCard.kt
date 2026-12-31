// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import io.github.enricof64.eri.ui.components.BrainMotion
import io.github.enricof64.eri.ui.components.rememberReduceMotion
import androidx.compose.foundation.Image
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Icon
import androidx.compose.ui.Alignment
import io.github.enricof64.eri.ui.components.rememberBrainHaptics
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalSummary
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*
import org.jetbrains.compose.resources.decodeToImageBitmap

/**
 * An approval asked from this conversation (SPEC §26.3): what, who, why, the
 * parameters, a countdown, and — only when this app's token can approve —
 * «Approva» (after the unlock) / «Nega». Otherwise «Approva sul telefono».
 * After the decision: the status, then the outcome in words with the raw
 * result behind «Dettagli tecnici».
 * SPEC §157.3: a request of ERI's browser also shows the page with the element
 * to click outlined ([loadImage]) and may offer «Consenti … per questa
 * sessione» (a second Approve, after the same unlock).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun InlineApprovalCard(
    card: ApprovalCard,
    sending: Boolean,
    error: String?,
    onDecide: ((approve: Boolean, remember: Boolean) -> Unit)?,
    loadImage: (suspend (id: String) -> ByteArray?)? = null,
) {
    val unlockThen = rememberUnlockThen()
    var now by androidx.compose.runtime.remember { mutableLongStateOf(kotlin.time.Clock.System.now().toEpochMilliseconds()) }
    LaunchedEffect(card.id, card.status) {
        while (card.status == "pending" && now < card.expiresMillis) {
            delay(1_000)
            now = kotlin.time.Clock.System.now().toEpochMilliseconds()
        }
    }
    val pending = ApprovalLogic.canDecide(card.status, card.expiresMillis, now)
    val haptics = rememberBrainHaptics()
    // the window the person had when the card first appeared: the ring shows how much of it is left
    val windowMs = androidx.compose.runtime.remember(card.id) { (card.expiresMillis - now).coerceAtLeast(0L) }
    val title = card.title.ifBlank { card.text }
    val unlockTitle = stringResource(Res.string.code_unlock_title, title)
    val unlockSub = stringResource(Res.string.approval_unlock_subtitle, assistantLabel())
    val noLock = stringResource(Res.string.code_unlock_none)
    var picture by androidx.compose.runtime.remember(card.id) { mutableStateOf<ImageBitmap?>(null) }
    LaunchedEffect(card.imageId) {
        val id = card.imageId ?: return@LaunchedEffect
        val bytes = loadImage?.invoke(id) ?: return@LaunchedEffect
        picture = runCatching { bytes.decodeToImageBitmap() }.getOrNull()
    }
    Surface(
        shape = MaterialTheme.shapes.large, color = BrainTheme.colors.amberDeep,
        modifier = Modifier.fillMaxWidth().border(1.dp, BrainTheme.colors.amberContainer, MaterialTheme.shapes.large),
    ) {
        Column(Modifier.padding(Space.md)) {
            Text(stringResource(Res.string.approval_card_label), style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.amber)
            Text(title, style = MaterialTheme.typography.titleSmall, color = BrainTheme.colors.t1,
                modifier = Modifier.padding(top = Space.xs))
            val decided = !pending
            val details = ApprovalSummary.details(card.result)
            val hasBody = card.agent.isNotBlank() || card.paramsText.isNotBlank() || card.imageId != null || details != null
            var expanded by remember(card.id) { mutableStateOf(false) }
            val showBody = !ApprovalCollapse.collapsed(decided, expanded)
            val reduce = rememberReduceMotion()
            AnimatedVisibility(showBody, enter = expandVertically(tween(BrainMotion.ms(200, reduce))) + fadeIn(tween(BrainMotion.ms(200, reduce))),
                exit = shrinkVertically(tween(BrainMotion.ms(160, reduce))) + fadeOut(tween(BrainMotion.ms(160, reduce)))) {
                Column {
            if (card.agent.isNotBlank()) Text(stringResource(Res.string.approval_card_agent, card.agent),
                style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            val projectLink = io.github.enricof64.eri.chatui.approval.ProjectLinkApproval.of(card)
            projectLink?.let { io.github.enricof64.eri.chatui.approval.ProjectLinkSummary(it, Modifier.padding(top = Space.xs)) }
            val params = card.paramsText.ifBlank { null }.takeIf { projectLink == null }
            params?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, color = BrainTheme.colors.t1,
                    modifier = Modifier.padding(top = Space.xs).horizontalScroll(rememberScrollState()))
            }
            picture?.let { bmp ->
                Image(bmp, contentDescription = stringResource(Res.string.approval_card_image, assistantLabel()), contentScale = ContentScale.Fit,
                    modifier = Modifier.padding(top = Space.sm).fillMaxWidth().heightIn(max = 260.dp).clip(MaterialTheme.shapes.medium))
            }
                }
            }
            if (ApprovalCollapse.canToggle(decided, hasBody)) TextButton(onClick = { expanded = !expanded }) {
                Text(stringResource(if (expanded) Res.string.approval_card_hide_request else Res.string.approval_card_show_request))
            }
            Spacer(Modifier.height(Space.sm))
            when {
                pending && card.canApprove && onDecide != null -> {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                        ApprovalCountdownRing(card.expiresMillis - now, windowMs)
                        Text(stringResource(Res.string.approval_card_expires, ApprovalLogic.countdown(card.expiresMillis, now)),
                            style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                    }
                    // wraps on a narrow screen or a large font instead of clipping
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.xs),
                        modifier = Modifier.padding(top = Space.xs)) {
                        Button(enabled = !sending && card.actionable(now), modifier = Modifier.heightIn(min = 48.dp), onClick = {
                            unlockThen(unlockTitle, unlockSub, noLock) {
                                haptics.confirm()
                                onDecide(true, false)
                            }
                        }) {
                            // the lock glyph says the unlock comes next
                            Icon(Icons.Rounded.Lock, null, Modifier.size(16.dp))
                            Spacer(Modifier.width(Space.xs))
                            Text(stringResource(Res.string.code_approve))
                        }
                        OutlinedButton(enabled = !sending && card.actionable(now), modifier = Modifier.heightIn(min = 48.dp),
                            onClick = { haptics.reject(); onDecide(false, false) }) {
                            Text(stringResource(Res.string.code_deny))
                        }
                    }
                    if (card.canRemember) {
                        // «Consenti su example.org per questa sessione»: the server's label, same unlock
                        TextButton(enabled = !sending && card.actionable(now), onClick = {
                            unlockThen(unlockTitle, unlockSub, noLock) {
                                onDecide(true, true)
                            }
                        }) { Text(card.remember.orEmpty()) }
                    }
                }
                pending -> Text(stringResource(Res.string.approval_card_on_phone), style = MaterialTheme.typography.bodyMedium,
                    color = BrainTheme.colors.t1)
                else -> Text(ApprovalLogic.decidedLabel(card.status, null, card.expiresMillis, now, ::hhmm) ?: ApprovalLogic.statusLabel(card.status),
                    style = MaterialTheme.typography.bodyMedium, color = BrainTheme.colors.t1)
            }
            error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.rose, modifier = Modifier.padding(top = Space.xs)) }
            val summary = card.summary?.takeIf { it.isNotBlank() } ?: ApprovalSummary.of(card.result)
            summary?.let {
                Text(card.outcomeTitle?.let { t -> "$t — $it" } ?: it, style = MaterialTheme.typography.bodySmall,
                    color = BrainTheme.colors.t1, modifier = Modifier.padding(top = Space.xs))
            }
            // SPEC §420: green / amber / red against what the person approved; nothing without a verdict
            io.github.enricof64.eri.chatui.approval.OutcomeCheckBadge(
                io.github.enricof64.eri.shared.model.OutcomeCheck.of(card.outcomeCheck), Modifier.padding(top = Space.xs))
            details?.takeIf { showBody }?.let { raw ->
                var open by rememberSaveable(card.id) { mutableStateOf(false) }
                TextButton(onClick = { open = !open }) {
                    Text(stringResource(if (open) Res.string.approval_details_hide else Res.string.approval_details_show))
                }
                if (open) Text(raw, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace,
                    color = BrainTheme.colors.t2, modifier = Modifier.horizontalScroll(rememberScrollState()))
            }
        }
    }
}

private fun hhmm(ms: Long): String = clockText(ms)
