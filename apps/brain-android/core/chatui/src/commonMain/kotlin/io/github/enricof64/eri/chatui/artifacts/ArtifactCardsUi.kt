package io.github.enricof64.eri.chatui.artifacts

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInFull
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.artifact_card_subtitle
import io.github.enricof64.eri.chatui.resources.artifact_inline_pending
import io.github.enricof64.eri.chatui.resources.artifact_inline_tap
import io.github.enricof64.eri.chatui.resources.artifact_open
import io.github.enricof64.eri.chatui.resources.artifact_open_full
import io.github.enricof64.eri.chatui.resources.artifact_preview_crashed
import io.github.enricof64.eri.chatui.resources.artifact_retry
import io.github.enricof64.eri.chatui.resources.artifact_type_ui
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** The artifact cards under an assistant message: a chip per artifact (opens the viewer), an inline page for a `ui` card. */
@Composable
internal fun ArtifactCards(host: ArtifactsHost, m: UiMessage, modifier: Modifier) {
    val refs = m.artifacts
    val pending = InlineCards.pending(m)
    if (refs.isEmpty() && !pending) return
    val open by host.viewer.state.collectAsState()
    Column(modifier, verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        refs.forEach { ref ->
            if (InlineCards.isInline(ref)) InlineArtifactCard(host, ref)
            else ArtifactChip(ref, selected = open.ref?.id == ref.id, onOpen = host::open)
        }
        if (pending) InlineCardPending()
    }
}

/** The card under an assistant message: icon by type, title, version, «Open». */
@Composable
fun ArtifactChip(ref: ArtifactRef, selected: Boolean, onOpen: (ArtifactRef) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(20.dp)
    val label = artifactTypeLabel(ref.type, ref.language)
    Row(
        modifier.widthIn(max = 420.dp).fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, if (selected) c.t1 else c.line), shape)
            .clickable(role = Role.Button) { onOpen(ref) }
            .padding(start = Space.md, end = Space.xs, top = Space.sm, bottom = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(artifactIcon(ref.type), null, Modifier.size(22.dp), tint = c.t2)
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(ref.title.ifBlank { label }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(stringResource(Res.string.artifact_card_subtitle, label, ref.version), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        TextButton(onClick = { onOpen(ref) }) { Text(stringResource(Res.string.artifact_open), color = if (selected) c.t1 else c.t2) }
    }
}

/**
 * An OpenUI card inside its message: the server's page in the sandboxed web view, as tall as its content (read by the
 * app, capped), with «Open full screen». At most [InlineCards.MAX_ALIVE] cards have a live web view; the others show a
 * placeholder and a tap brings the card back.
 */
@Composable
internal fun InlineArtifactCard(host: ArtifactsHost, ref: ArtifactRef) {
    val c = BrainTheme.colors
    val k = host.viewer.inlineKey(ref)
    val states by host.viewer.inline.collectAsState()
    val alive by host.budget.alive.collectAsState()
    val windowPx = LocalWindowInfo.current.containerSize.height
    val density = LocalDensity.current.density
    val maxDp = InlineCards.maxDp((windowPx / density).toInt())
    var height by remember(k) { mutableIntStateOf(host.heights[k] ?: InlineCards.START_DP) }
    var measured by remember(k) { mutableStateOf(host.heights.containsKey(k)) }
    var crashed by remember(k) { mutableStateOf(false) }
    var sandboxFailed by remember(k) { mutableStateOf(false) }
    LaunchedEffect(k) { host.viewer.loadInline(ref) }
    DisposableEffect(k) {
        host.budget.acquire(k)
        onDispose { host.budget.release(k) }
    }
    val shape = RoundedCornerShape(20.dp)
    Column(Modifier.widthIn(max = 760.dp).fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape)) {
        val state = states[k]
        val textMode = crashed || sandboxFailed || state is InlineCardState.Failed
        Box(Modifier.fillMaxWidth().then(if (textMode) Modifier else Modifier.height(height.dp)).clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))) {
            when {
                crashed -> CardText(stringResource(Res.string.artifact_preview_crashed)) { crashed = false }
                sandboxFailed -> CardText(ref.title) { sandboxFailed = false }
                state is InlineCardState.Failed -> CardText(state.text.ifBlank { state.error }) { host.viewer.loadInline(ref, retry = true) }
                state is InlineCardState.Ready && k in alive -> {
                    host.platform.Surface(
                        ArtifactSurfaceSpec(
                            html = state.html, documentKey = k, artifactType = InlineCards.TYPE, background = c.bg,
                            onRendererGone = { crashed = true }, onSandboxFailed = { sandboxFailed = true },
                            onCardMessage = { msg -> host.onCardMessage(ref, msg) },
                            onContentHeight = { reported ->
                                InlineCards.heightDp(reported, maxDp)?.let { h -> height = h; measured = true; host.heights[k] = h }
                            },
                        ),
                        Modifier.fillMaxSize().alpha(if (measured) 1f else 0f),
                    )
                    if (!measured) CardSkeleton()
                }
                state is InlineCardState.Ready ->
                    Box(Modifier.fillMaxSize().clickable { host.budget.acquire(k) }) { CardSkeleton(stringResource(Res.string.artifact_inline_tap)) }
                else -> CardSkeleton()
            }
        }
        Row(Modifier.fillMaxWidth().padding(start = Space.md, end = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            Text(ref.title.ifBlank { stringResource(Res.string.artifact_type_ui) }, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            TextButton(onClick = { host.open(ref) }) {
                Icon(Icons.Rounded.OpenInFull, null, Modifier.size(14.dp), tint = c.t2)
                Spacer(Modifier.width(6.dp))
                Text(stringResource(Res.string.artifact_open_full), style = BrainType.meta, color = c.t2)
            }
        }
    }
}

/** While `mostra_ui` is running: where the card will appear. */
@Composable
internal fun InlineCardPending() {
    val c = BrainTheme.colors
    Column(Modifier.widthIn(max = 760.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(c.s1).border(BorderStroke(1.dp, c.line), RoundedCornerShape(20.dp))) {
        Box(Modifier.fillMaxWidth().height(120.dp)) { CardSkeleton() }
        Text(stringResource(Res.string.artifact_inline_pending), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = Space.md, vertical = Space.sm))
    }
}

@Composable
private fun CardText(text: String, retry: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        Text(text, style = BrainType.body, color = c.t1)
        TextButton(onClick = retry) { Text(stringResource(Res.string.artifact_retry), color = c.t2) }
    }
}

@Composable
private fun CardSkeleton(label: String? = null) {
    val c = BrainTheme.colors
    val pulse by rememberInfiniteTransition(label = "inline-card").animateFloat(0.45f, 1f, infiniteRepeatable(tween(700), RepeatMode.Reverse), label = "inline-card-pulse")
    Column(Modifier.fillMaxSize().padding(Space.md), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        listOf(0.45f, 0.85f, 0.65f).forEachIndexed { i, w ->
            Box(Modifier.fillMaxWidth(w).height(if (i == 0) 18.dp else 14.dp).alpha(pulse).clip(RoundedCornerShape(7.dp)).background(c.s2))
        }
        label?.let { Text(it, style = BrainType.meta, color = c.t3) }
    }
}
