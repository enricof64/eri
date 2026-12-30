// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.SearchOff
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.TouchTarget

/**
 * Shared state components. Texts are always passed in (the callers own the en/it strings), so a screen
 * never shows a literal from here. One primary action per state; a second one is only ever secondary.
 */

/** A labelled action of a state or banner. */
class BrainAction(val label: String, val onClick: () -> Unit)

/** Empty list or empty search: 56 dp icon tile, title, one line of explanation, at most one primary action. */
@Composable
fun BrainEmptyState(
    icon: ImageVector,
    title: String,
    modifier: Modifier = Modifier,
    body: String? = null,
    primary: BrainAction? = null,
    secondary: BrainAction? = null,
) {
    val c = BrainTheme.colors
    Column(
        modifier.fillMaxWidth().padding(horizontal = Space.xl, vertical = Space.xxl),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(Space.sm),
    ) {
        Box(Modifier.size(56.dp).clip(RoundedCornerShape(Radii.iconTile)).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = c.t2, modifier = Modifier.size(24.dp))
        }
        Spacer(Modifier.height(Space.xs))
        Text(title, style = BrainType.cardTitle, color = c.t1, textAlign = TextAlign.Center, modifier = Modifier.semantics { heading() })
        if (body != null) Text(body, style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
        if (primary != null) {
            Spacer(Modifier.height(Space.sm))
            Button(primary.onClick, Modifier.heightIn(min = TouchTarget.min), shape = CircleShape) { Text(primary.label) }
        }
        if (secondary != null) TextButton(secondary.onClick, Modifier.heightIn(min = TouchTarget.min)) { Text(secondary.label) }
    }
}

/** The shape of the content a [BrainLoading] stands in for. */
enum class BrainLoadingKind { List, Cards, Detail }

/**
 * Placeholder with the shapes of the real content. One text alternative and a polite live region for a
 * screen reader (not one per bar); it stands still under reduce-motion.
 */
@Composable
fun BrainLoading(
    description: String,
    modifier: Modifier = Modifier,
    kind: BrainLoadingKind = BrainLoadingKind.List,
    rows: Int = 6,
) {
    val c = BrainTheme.colors
    val reduce = rememberReduceMotion()
    val alpha = if (reduce) 1f else {
        val a by rememberInfiniteTransition(label = "brain-loading").animateFloat(
            initialValue = 0.55f, targetValue = 1f, label = "alpha",
            animationSpec = infiniteRepeatable(tween(1400, easing = FastOutSlowInEasing), RepeatMode.Reverse),
        )
        a
    }
    val block = Modifier.clip(RoundedCornerShape(Radii.thumb)).background(c.s3)
    Column(
        modifier.fillMaxWidth().alpha(alpha).clearAndSetSemantics { contentDescription = description; liveRegion = LiveRegionMode.Polite },
        verticalArrangement = Arrangement.spacedBy(if (kind == BrainLoadingKind.Cards) Space.cardGap else 0.dp),
    ) {
        when (kind) {
            BrainLoadingKind.List -> repeat(rows) { i ->
                Row(Modifier.fillMaxWidth().heightIn(min = 64.dp).padding(horizontal = Space.lg, vertical = Space.md), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(40.dp).clip(CircleShape).background(c.s3))
                    Spacer(Modifier.width(Space.md))
                    Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                        Box(block.fillMaxWidth(if (i % 2 == 0) 0.55f else 0.4f).height(14.dp))
                        Box(block.fillMaxWidth(if (i % 2 == 0) 0.85f else 0.7f).height(12.dp))
                    }
                }
            }
            BrainLoadingKind.Cards -> repeat(rows.coerceAtMost(4)) {
                Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.card)).background(c.s1).padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                    Box(block.fillMaxWidth(0.4f).height(14.dp))
                    Box(block.fillMaxWidth(0.65f).height(28.dp))
                    Box(block.fillMaxWidth(0.85f).height(12.dp))
                }
            }
            BrainLoadingKind.Detail -> Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.md)) {
                Box(block.fillMaxWidth(0.6f).height(24.dp))
                Box(block.fillMaxWidth(0.35f).height(12.dp))
                Spacer(Modifier.height(Space.sm))
                repeat(rows.coerceAtMost(8)) { i -> Box(block.fillMaxWidth(if (i % 3 == 2) 0.6f else 1f).height(14.dp)) }
            }
        }
    }
}

/** Why a read failed; picks the icon (the wording is the caller's). */
enum class BrainErrorKind(val icon: ImageVector) {
    Offline(Icons.Rounded.CloudOff),
    Auth(Icons.Rounded.Lock),
    Server(Icons.Rounded.ErrorOutline),
    NotFound(Icons.Rounded.SearchOff),
}

/**
 * Error with one primary action (retry) and the technical code behind a disclosure. The disclosure only
 * shows when [details] is given; [detailsLabel] is its toggle text.
 */
@Composable
fun BrainErrorState(
    kind: BrainErrorKind,
    title: String,
    modifier: Modifier = Modifier,
    body: String? = null,
    retry: BrainAction? = null,
    details: String? = null,
    detailsLabel: String? = null,
    icon: ImageVector = kind.icon,
) {
    val c = BrainTheme.colors
    var open by rememberSaveable { mutableStateOf(false) }
    Column(
        modifier.fillMaxWidth().padding(Space.xl),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(Space.sm),
    ) {
        Box(Modifier.size(56.dp).clip(RoundedCornerShape(Radii.iconTile)).background(c.roseContainer), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = c.rose, modifier = Modifier.size(24.dp))
        }
        Spacer(Modifier.height(Space.xs))
        Text(title, style = BrainType.cardTitle, color = c.t1, textAlign = TextAlign.Center, modifier = Modifier.semantics { heading(); liveRegion = LiveRegionMode.Polite })
        if (body != null) Text(body, style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
        if (retry != null) {
            Spacer(Modifier.height(Space.sm))
            Button(retry.onClick, Modifier.heightIn(min = TouchTarget.min), shape = CircleShape) { Text(retry.label) }
        }
        if (details != null && detailsLabel != null) {
            TextButton({ open = !open }, Modifier.heightIn(min = TouchTarget.min)) { Text(detailsLabel, style = BrainType.label) }
            if (open) Text(details, style = BrainType.mono, color = c.t3, textAlign = TextAlign.Center)
        }
    }
}

/** What a banner is about. The colour lives in the dot, never in the text. */
enum class BrainTone { Info, Warn, Offline, Demo, Error }

@Composable
private fun BrainTone.dot(): Color = BrainTheme.colors.let {
    when (this) {
        BrainTone.Info -> it.aqua
        BrainTone.Warn -> it.amber
        BrainTone.Offline -> it.t3
        BrainTone.Demo -> it.lilac
        BrainTone.Error -> it.rose
    }
}

/** Inline notice: tone dot, one text, optional action and dismiss. Replaces the four local banners. */
@Composable
fun BrainBanner(
    tone: BrainTone,
    text: String,
    modifier: Modifier = Modifier,
    action: BrainAction? = null,
    dismiss: BrainAction? = null,
) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.banner)).background(c.s2)
            .padding(start = Space.lg, end = if (action != null || dismiss != null) Space.sm else Space.lg, top = Space.sm, bottom = Space.sm)
            .heightIn(min = TouchTarget.min - Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(8.dp).clip(CircleShape).background(tone.dot()))
        Spacer(Modifier.width(Space.md))
        Text(text, Modifier.weight(1f), style = BrainType.listMeta, color = c.t1)
        if (action != null) TextButton(action.onClick, Modifier.heightIn(min = TouchTarget.min)) { Text(action.label, style = BrainType.label) }
        if (dismiss != null) TextButton(dismiss.onClick, Modifier.heightIn(min = TouchTarget.min)) { Text(dismiss.label, style = BrainType.label) }
    }
}
