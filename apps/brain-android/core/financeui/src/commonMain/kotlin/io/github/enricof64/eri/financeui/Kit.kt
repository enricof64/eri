// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import io.github.enricof64.eri.ui.components.reducedMotion
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected as semanticsSelected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceReason
import io.github.enricof64.eri.finance.Offline
import io.github.enricof64.eri.finance.TotalBasis
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

// The pieces every screen of the app shares: the number style of the language, the loading / unavailable / offline states of a read,
// the line under each total that says what it includes, a segmented switch. No amounts are logged anywhere in this module.

/** The separators and the symbol position of the current language (they live in the string resources, so it/en are one mechanism). */
@Composable
internal fun rememberNumberStyle(): NumberStyle {
    val thousands = stringResource(Res.string.fmt_thousands)
    val decimal = stringResource(Res.string.fmt_decimal)
    val pattern = stringResource(Res.string.fmt_money)
    return remember(thousands, decimal, pattern) { NumberStyle(thousands, decimal, pattern) }
}

/** One read of the contract as a screen: a spinner, the reason it has nothing, or the content (with a banner when it is the saved copy). */
@Composable
internal fun <T> LoadBox(load: FinanceLoad<T>, onRetry: () -> Unit, modifier: Modifier = Modifier, content: @Composable (T) -> Unit) {
    when (load) {
        is FinanceLoad.Loading -> LoadingSkeleton(modifier)
        is FinanceLoad.Unavailable -> StateCard(load.reason, onRetry, modifier)
        is FinanceLoad.Ready -> Column(modifier, verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
            load.offline?.let { OfflineBanner(it) }
            content(load.data)
        }
    }
}

/**
 * What a screen shows while a read is on its way: the shape of the cards that will come, softly pulsing, instead of a spinner on an empty page.
 * One text alternative ("Loading") for a screen reader, not one per bar.
 */
@Composable
internal fun LoadingSkeleton(modifier: Modifier = Modifier, cards: Int = 2) {
    val c = BrainTheme.colors
    val loading = stringResource(Res.string.loading_desc)
    // reduce-motion: a still skeleton, no endless pulse
    val still = reducedMotion()
    val pulse by rememberInfiniteTransition(label = "skeleton").animateFloat(
        initialValue = 0.55f, targetValue = 1f, label = "alpha",
        animationSpec = infiniteRepeatable(tween(durationMillis = 1400, easing = FastOutSlowInEasing), RepeatMode.Reverse),
    )
    val alpha = if (still) 1f else pulse
    Column(modifier.fillMaxWidth().alpha(alpha).clearAndSetSemantics { contentDescription = loading; liveRegion = LiveRegionMode.Polite }, verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        repeat(cards) {
            Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.card)).background(c.s1).padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Box(Modifier.fillMaxWidth(0.4f).height(14.dp).clip(RoundedCornerShape(4.dp)).background(c.s3))
                Box(Modifier.fillMaxWidth(0.65f).height(28.dp).clip(RoundedCornerShape(6.dp)).background(c.s3))
                Box(Modifier.fillMaxWidth(0.85f).height(12.dp).clip(RoundedCornerShape(4.dp)).background(c.s3))
            }
        }
    }
}

@Composable
internal fun OfflineBanner(offline: Offline) {
    val text = if (offline.daysOld <= 0) stringResource(Res.string.offline_today) else pluralStringResource(Res.plurals.offline_days, offline.daysOld, offline.daysOld)
    Text(text, style = BrainType.meta, color = BrainTheme.colors.amber, modifier = Modifier.padding(horizontal = Space.xs))
}

/** What a screen says when a read has nothing: off, not linked, refused, too new for this app, or just unreachable (with a retry). */
@Composable
internal fun StateCard(reason: FinanceReason, onRetry: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val (title, body, retry) = when (reason) {
        FinanceReason.DISABLED -> Triple(Res.string.state_disabled_title, Res.string.state_disabled_body, false)
        FinanceReason.NOT_LINKED, FinanceReason.NO_BANK_ACCOUNTS -> Triple(Res.string.state_not_linked_title, Res.string.state_not_linked_body, false)
        FinanceReason.AUTH -> Triple(Res.string.state_error_title, Res.string.state_auth_body, false)
        FinanceReason.DECODE -> Triple(Res.string.state_error_title, Res.string.state_decode_body, false)
        else -> Triple(Res.string.state_error_title, Res.string.state_error_body, true)
    }
    Column(modifier.fillMaxWidth().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        Box(Modifier.size(52.dp).clip(RoundedCornerShape(14.dp)).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(if (reason == FinanceReason.AUTH) Icons.Rounded.Lock else Icons.Rounded.AccountBalance, null, tint = c.t2)
        }
        Text(stringResource(title), style = BrainType.cardTitle, color = c.t1, textAlign = TextAlign.Center)
        Text(stringResource(body), style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
        if (retry) TextButton(onClick = onRetry) { Text(stringResource(Res.string.state_retry)) }
    }
}

/** Under every total: where it comes from and as of when; on tap, what it includes and leaves out. A number never stands alone. */
@Composable
internal fun BasisLine(basis: TotalBasis, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var open by rememberSaveable { mutableStateOf(false) }
    val toggle = stringResource(Res.string.basis_toggle)
    val date = rememberFriendlyDate()
    val summary = listOfNotNull(
        basis.source.takeIf { it.isNotBlank() }?.let { stringResource(Res.string.basis_from, it) },
        basis.asOf?.takeIf { it.isNotBlank() }?.let { stringResource(Res.string.as_of, date(it)) },
    ).joinToString(" · ")
    Column(modifier.heightIn(min = 48.dp).clickable(onClickLabel = toggle) { open = !open }.semantics { role = Role.Button }.padding(vertical = Space.xs), verticalArrangement = Arrangement.Center) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Info, null, tint = c.t3, modifier = Modifier.size(14.dp))
            Spacer(Modifier.width(Space.sm))
            Text(summary.ifEmpty { toggle }, style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
            Icon(if (open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(16.dp))
        }
        if (open) {
            Spacer(Modifier.height(Space.xs))
            if (basis.includes.isNotEmpty()) Text(stringResource(Res.string.basis_includes, basis.includes.joinToString(", ")), style = BrainType.meta, color = c.t2)
            if (basis.excludes.isNotEmpty()) Text(stringResource(Res.string.basis_excludes, basis.excludes.joinToString(", ")), style = BrainType.meta, color = c.t2)
            if (basis.note.isNotBlank()) Text(basis.note, style = BrainType.meta, color = c.t2)
        }
    }
}

/** From this font scale the segmented switch stops sharing the width equally and scrolls sideways instead of cutting a word. */
internal const val SEGMENTED_SCROLL_FONT_SCALE = 1.15f

/** From this many options the equal split is too narrow for a word even at the normal text size (a tab strip of four or more on a phone). */
internal const val SEGMENTED_SCROLL_OPTIONS = 4

internal fun segmentedScrolls(fontScale: Float, options: Int = 0): Boolean = fontScale > SEGMENTED_SCROLL_FONT_SCALE || options >= SEGMENTED_SCROLL_OPTIONS

/** Which edges of a sideways-scrolling strip still hide something: (before, after). Pure, so a test pins it. */
internal fun scrollCues(value: Int, max: Int): Pair<Boolean, Boolean> = (value > 0) to (value < max)

/** A short segmented switch (Personal / Family, the three total views). At large text sizes it scrolls sideways: a label is never cut. */
@Composable
internal fun <T> Segmented(options: List<T>, selected: T, label: @Composable (T) -> String, onSelect: (T) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val scrolls = segmentedScrolls(LocalDensity.current.fontScale, options.size)
    val scroll = rememberScrollState()
    val (before, after) = scrollCues(scroll.value, scroll.maxValue)
    Box(modifier.clip(RoundedCornerShape(12.dp)).background(c.s2)) {
        Row(
            Modifier.then(if (scrolls) Modifier.horizontalScroll(scroll) else Modifier).padding(3.dp),
            horizontalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            options.forEach { o ->
                val on = o == selected
                Box(
                    (if (scrolls) Modifier else Modifier.weight(1f)).heightIn(min = 48.dp).clip(RoundedCornerShape(10.dp)).background(if (on) c.s1 else c.s2)
                        .clickable { onSelect(o) }.semantics { role = Role.Tab; semanticsSelected = on }.padding(vertical = Space.sm, horizontal = Space.md),
                    contentAlignment = Alignment.Center,
                ) { Text(label(o), style = BrainType.label, color = if (on) c.t1 else c.t3, maxLines = 1, softWrap = false) }
            }
        }
        // a chevron on the edge that still hides tabs: the strip is known to scroll
        if (scrolls && before) Icon(Icons.AutoMirrored.Rounded.KeyboardArrowLeft, null, tint = c.t1, modifier = Modifier.align(Alignment.CenterStart).background(c.s2).size(24.dp))
        if (scrolls && after) Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, tint = c.t1, modifier = Modifier.align(Alignment.CenterEnd).background(c.s2).size(24.dp))
    }
}

/** A circle with the initials of an institution or holding (logos are never bundled). */
@Composable
internal fun Initials(name: String, size: Int = 36) {
    val c = BrainTheme.colors
    val text = name.split(' ', '-', '·').filter { it.isNotBlank() }.take(2).joinToString("") { it.first().uppercase() }
    Box(Modifier.size(size.dp).clip(CircleShape).background(c.s3), contentAlignment = Alignment.Center) {
        Text(text, style = BrainType.label, color = c.t1)
    }
}
