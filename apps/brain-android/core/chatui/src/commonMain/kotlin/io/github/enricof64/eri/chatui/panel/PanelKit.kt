// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_error_generic
import io.github.enricof64.eri.chatui.resources.chat_error_title
import io.github.enricof64.eri.chatui.resources.chat_offline_body
import io.github.enricof64.eri.chatui.resources.chat_offline_title
import io.github.enricof64.eri.chatui.resources.chat_retry
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.CancellationException
import org.jetbrains.compose.resources.stringResource

/** A page's data: loading, loaded, or failed (and whether the server was simply unreachable). */
sealed interface PanelLoad<out T> {
    data object Loading : PanelLoad<Nothing>
    data class Ok<T>(val value: T) : PanelLoad<T>
    data class Failed(val offline: Boolean) : PanelLoad<Nothing>
}

/** Loads [block] now and again when [reload] is called; the state survives recomposition. */
class PanelLoader<T> internal constructor(val state: PanelLoad<T>, val reload: () -> Unit, internal val set: (PanelLoad<T>) -> Unit)

@Composable
fun <T> rememberPanelLoad(key: Any? = null, block: suspend () -> T): PanelLoader<T> {
    var state by remember(key) { mutableStateOf<PanelLoad<T>>(PanelLoad.Loading) }
    var tick by remember(key) { mutableIntStateOf(0) }
    LaunchedEffect(key, tick) {
        try {
            state = PanelLoad.Ok(block())
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            state = PanelLoad.Failed(offline = if (e is BrainApiException) e.isNetwork else true)
        }
    }
    return PanelLoader(state, reload = { tick++ }, set = { state = it })
}

/** The page body of a [PanelLoader]: the orb while loading, the error state with «Retry», or [content]. */
@Composable
fun <T> PanelLoader<T>.Body(content: @Composable (T) -> Unit) {
    when (val s = state) {
        PanelLoad.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { EriOrb(size = 72.dp, mode = OrbMode.THINKING) }
        is PanelLoad.Failed -> ErrorState(
            title = stringResource(if (s.offline) Res.string.chat_offline_title else Res.string.chat_error_title),
            message = stringResource(if (s.offline) Res.string.chat_offline_body else Res.string.chat_error_generic),
            actionLabel = stringResource(Res.string.chat_retry),
            onAction = reload,
            modifier = Modifier.padding(top = 32.dp),
        )
        is PanelLoad.Ok -> content(s.value)
    }
}

/** `#rrggbb` to a colour, or null. */
fun parsePanelColor(hex: String?): Color? {
    val h = hex?.trim()?.removePrefix("#") ?: return null
    if (h.length != 6) return null
    return h.toLongOrNull(16)?.let { Color(0xFF000000 or it) }
}

/** A round badge with a glyph (an emoji or a letter) on the item's colour, as the agent avatar and the project badge. */
@Composable
fun PanelBadge(glyph: String, color: String?, size: Int = 40) {
    val c = BrainTheme.colors
    val tint = parsePanelColor(color)
    Box(
        Modifier.size(size.dp).clip(RoundedCornerShape((size * 0.32f).dp))
            .background(tint?.copy(alpha = 0.18f) ?: c.s2)
            .border(BorderStroke(1.dp, tint?.copy(alpha = 0.5f) ?: c.line), RoundedCornerShape((size * 0.32f).dp)),
        contentAlignment = Alignment.Center,
    ) { Text(glyph, fontSize = (size * 0.45f).sp, color = c.t1) }
}

/** The small quiet marker of a row (the «Work» tag of a project of a work space). */
@Composable
fun PanelMarker(text: String) {
    val c = BrainTheme.colors
    Text(
        text, style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t2,
        modifier = Modifier.clip(CircleShape).border(BorderStroke(1.dp, c.line2), CircleShape).padding(horizontal = 8.dp, vertical = 1.dp),
    )
}
