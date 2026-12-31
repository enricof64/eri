// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.artifacts

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel
import android.graphics.Bitmap
import android.graphics.Canvas
import android.util.LruCache
import android.webkit.WebView
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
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
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chatui.artifacts.InlineCardState
import io.github.enricof64.eri.chatui.artifacts.InlineCards
import io.github.enricof64.eri.chatui.artifacts.InlineWebViewBudget
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.flow.StateFlow
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * What the message list needs to draw OpenUI cards inline (one per chat
 * screen): the rendered pages ([ArtifactViewerModel.inline]), the WebView
 * budget, the measured heights and the snapshots of cards without a WebView.
 */
class InlineCardHost(
    val states: StateFlow<Map<String, InlineCardState>>,
    val keyOf: (ArtifactRef) -> String,
    val load: (ArtifactRef, Boolean) -> Unit,
    /** A validated message of THAT card ([ArtifactCardChannel]): follow-up or action. */
    val onCardMessage: (ArtifactRef, ArtifactCardChannel.Message) -> Unit,
    val budget: InlineWebViewBudget = InlineWebViewBudget(),
) : InlineCardSlot {
    @Composable
    override fun Card(ref: ArtifactRef, onOpenFull: (ArtifactRef) -> Unit) = InlineArtifactCard(ref, this, onOpenFull)

    @Composable
    override fun Pending() = InlineCardPending()

    internal val heights = HashMap<String, Int>()
    internal val snapshots = object : LruCache<String, Bitmap>(SNAPSHOT_BYTES) {
        override fun sizeOf(key: String, value: Bitmap) = value.byteCount
    }

    private companion object {
        const val SNAPSHOT_BYTES = 12 * 1024 * 1024
    }
}

/**
 * An OpenUI card inside its message: the server's page in the hardened
 * WebView, as tall as its content (up to [InlineCards.maxDp]), with «Apri a
 * tutto schermo» to the viewer. Off budget: the last snapshot (or a
 * placeholder), a tap brings the card back.
 */
@Composable
fun InlineArtifactCard(ref: ArtifactRef, host: InlineCardHost, onOpenFull: (ArtifactRef) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val k = host.keyOf(ref)
    val states by host.states.collectAsStateWithLifecycle()
    val alive by host.budget.alive.collectAsStateWithLifecycle()
    val maxDp = InlineCards.maxDp(LocalConfiguration.current.screenHeightDp)
    var height by remember(k) { mutableIntStateOf(host.heights[k] ?: InlineCards.START_DP) }
    var measured by remember(k) { mutableStateOf(host.heights.containsKey(k)) }
    var crashed by remember(k) { mutableStateOf(false) }
    LaunchedEffect(k) { host.load(ref, false) }
    DisposableEffect(k) {
        host.budget.acquire(k)
        onDispose { host.budget.release(k) }
    }
    val title = ref.title.ifBlank { stringResource(Res.string.artifact_type_ui) }
    Surface(
        shape = RoundedCornerShape(Radii.tile),
        color = c.s1,
        border = BorderStroke(1.dp, c.line),
        modifier = modifier.widthIn(max = 760.dp).fillMaxWidth(),
    ) {
        Column {
            val state = states[k]
            val textMode = crashed || state is InlineCardState.Failed
            Box(Modifier.fillMaxWidth().then(if (textMode) Modifier else Modifier.height(height.dp))
                .clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))) {
                when {
                    crashed -> CardText(stringResource(Res.string.artifact_preview_crashed), retry = { crashed = false })
                    state is InlineCardState.Failed -> CardText(state.text.ifBlank { state.error }, retry = { host.load(ref, true) })
                    state is InlineCardState.Ready && k in alive -> {
                        val snap = host.snapshots.get(k)
                        InlineWebView(
                            html = state.html, documentKey = k, background = MaterialTheme.colorScheme.surface, maxDp = maxDp,
                            onHeight = { h -> height = h; measured = true; host.heights[k] = h },
                            onSnapshot = { b -> host.snapshots.put(k, b) },
                            onMessage = { m -> host.onCardMessage(ref, m) },
                            onGone = { crashed = true },
                            modifier = Modifier.fillMaxSize().alpha(if (measured) 1f else 0f),
                        )
                        if (!measured) {
                            if (snap != null) Snapshot(snap) else Skeleton()
                        }
                    }
                    state is InlineCardState.Ready -> {
                        // no WebView for this one now: its last picture, a tap brings it back
                        val snap = host.snapshots.get(k)
                        Box(Modifier.fillMaxSize().clickable { host.budget.acquire(k) }) {
                            if (snap != null) Snapshot(snap) else Skeleton(stringResource(Res.string.artifact_inline_tap))
                        }
                    }
                    else -> Skeleton()
                }
            }
            CardBar(title) { onOpenFull(ref) }
        }
    }
}

/** While `mostra_ui` is running: where the card will appear. */
@Composable
fun InlineCardPending(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Surface(
        shape = RoundedCornerShape(Radii.tile), color = c.s1, border = BorderStroke(1.dp, c.line),
        modifier = modifier.widthIn(max = 760.dp).fillMaxWidth(),
    ) {
        Column {
            Box(Modifier.fillMaxWidth().height(120.dp)) { Skeleton() }
            Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm)) {
                Text(stringResource(Res.string.artifact_inline_pending), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun CardBar(title: String, onOpenFull: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = Space.md, end = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        TextButton(onClick = onOpenFull) {
            Icon(Icons.Rounded.OpenInFull, null, Modifier.size(14.dp))
            Spacer(Modifier.width(6.dp))
            Text(stringResource(Res.string.artifact_open_full), style = MaterialTheme.typography.labelMedium)
        }
    }
}

@Composable
private fun CardText(text: String, retry: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        Text(text, style = MaterialTheme.typography.bodyMedium)
        TextButton(onClick = retry, contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) {
            Text(stringResource(Res.string.retry))
        }
    }
}

@Composable
private fun Snapshot(b: Bitmap) {
    Image(b.asImageBitmap(), contentDescription = null, contentScale = ContentScale.FillWidth,
        alignment = Alignment.TopCenter, modifier = Modifier.fillMaxSize())
}

@Composable
private fun Skeleton(label: String? = null) {
    val c = BrainTheme.colors
    val pulse by rememberInfiniteTransition(label = "inline-card").animateFloat(
        0.45f, 1f, infiniteRepeatable(tween(700), RepeatMode.Reverse), label = "inline-card-pulse",
    )
    Column(Modifier.fillMaxSize().padding(Space.md), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        listOf(0.45f, 0.85f, 0.65f).forEachIndexed { i, w ->
            Box(Modifier.fillMaxWidth(w).height(if (i == 0) 18.dp else 14.dp).alpha(pulse)
                .clip(RoundedCornerShape(7.dp)).background(c.s2))
        }
        label?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}

/**
 * The card's WebView: [applyArtifactPolicy] exactly as the viewer, the card
 * channel bound to THIS page ([cardReader]); once the page is loaded the app
 * reads the card's height a few times (the renderer draws asynchronously) and
 * keeps a small snapshot for when the WebView is gone.
 */
@Composable
private fun InlineWebView(
    html: String,
    documentKey: String,
    background: Color,
    maxDp: Int,
    onHeight: (Int) -> Unit,
    onSnapshot: (Bitmap) -> Unit,
    onMessage: (ArtifactCardChannel.Message) -> Unit,
    onGone: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val height = rememberUpdatedState(onHeight)
    val snap = rememberUpdatedState(onSnapshot)
    val msg = rememberUpdatedState(onMessage)
    val gone = rememberUpdatedState(onGone)
    key(documentKey) {
        AndroidView(
            factory = { ctx ->
                WebView(ctx).apply {
                    applyArtifactPolicy(
                        { gone.value() },
                        cardReader(html, InlineCards.TYPE) { m -> msg.value(m) },
                        onPageFinished = { wv ->
                            for (delay in MEASURE_AT) wv.postDelayed({
                                if (!wv.isAttachedToWindow) return@postDelayed
                                wv.evaluateJavascript(InlineCards.MEASURE_JS) { r -> InlineCards.heightDp(r, maxDp)?.let { height.value(it) } }
                                if (delay == MEASURE_AT.last()) wv.postDelayed({ if (wv.isAttachedToWindow) snapshot(wv)?.let { snap.value(it) } }, 300)
                            }, delay)
                        },
                    )
                    setBackgroundColor(background.toArgb())
                    loadDataWithBaseURL(ArtifactWebViewPolicy.BASE_URL, html, ArtifactWebViewPolicy.MIME, ArtifactWebViewPolicy.ENCODING, null)
                }
            },
            onRelease = { wv ->
                wv.stopLoading()
                wv.destroy()
            },
            modifier = modifier,
        )
    }
}

private val MEASURE_AT = listOf(200L, 700L, 1600L, 3200L)

/** A half-size picture of the card (null when it cannot be drawn). */
private fun snapshot(wv: WebView): Bitmap? = runCatching {
    if (wv.width <= 0 || wv.height <= 0) return null
    val scale = 0.5f
    val b = Bitmap.createBitmap((wv.width * scale).toInt().coerceAtLeast(1), (wv.height * scale).toInt().coerceAtLeast(1), Bitmap.Config.RGB_565)
    Canvas(b).apply { scale(scale, scale) }.also { wv.draw(it) }
    b
}.getOrNull()
