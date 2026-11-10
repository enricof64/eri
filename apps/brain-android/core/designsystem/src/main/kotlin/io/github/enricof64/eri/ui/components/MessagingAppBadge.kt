package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Chat
import androidx.compose.material.icons.rounded.Sms
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode

/**
 * One messaging integration's badge identity (DESIGN.md §1/§2): a colour token, a generic
 * (never a brand logo) Material icon, and this account's 1-based position among every known
 * account of the same integration — `0`/`1` for the only or first one (no index badge), `2`,
 * `3`, … for the rest (e.g. a second WhatsApp number). Deliberately generic — not tied to
 * [io.github.enricof64.eri.messaggi.domain.RoomSource] or any other app's own model — so a
 * future integration (Telegram, Signal, …) is one new mapping at the call site, nothing new
 * here.
 */
@Immutable
data class MessagingApp(val id: String, val color: Color, val icon: ImageVector, val index: Int = 0)

/**
 * The avatar app badge (DESIGN.md §2 "App badge on the avatar"): a filled circle at the
 * bottom-right of the avatar it is laid over, with an index chip above it when [MessagingApp.index]
 * says this is not the only/first account of that kind. A [BoxScope] extension — not a
 * standalone composable with its own size — so it is always used the same way [BrainBadge] (this
 * package's unread-count dot) already is: as one more aligned child inside the
 * `Box { Avatar(...); MessagingAppBadge(...) }` that already wraps the avatar, which is also
 * exactly how a future chip, nav-rail item or "Invia con" row is expected to reuse it.
 *
 * [borderColor] is the surface the avatar sits on (DESIGN.md: "the border takes the surface
 * colour behind it, not literally white") — callers on a card/chip/sheet pass their own `s1`/`s2`
 * instead of the default screen [BrainTheme.colors.bg].
 */
@Composable
fun BoxScope.MessagingAppBadge(
    app: MessagingApp,
    borderColor: Color = BrainTheme.colors.bg,
    badgeSize: Dp = 20.dp,
) {
    val c = BrainTheme.colors
    if (app.index > 1) {
        Box(
            Modifier.align(Alignment.TopEnd).offset(x = 3.dp, y = (-2).dp)
                .size(13.dp).clip(CircleShape).background(c.t1),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                app.index.toString(),
                color = c.bg,
                fontSize = 8.sp,
                fontWeight = FontWeight.Bold,
                style = BrainType.mono,
            )
        }
    }
    Box(
        Modifier.align(Alignment.BottomEnd).offset(x = 3.dp, y = 3.dp)
            .size(badgeSize).clip(CircleShape).background(borderColor),
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier.size(badgeSize - 4.dp).clip(CircleShape).background(app.color),
            contentAlignment = Alignment.Center,
        ) {
            Icon(app.icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(12.dp))
        }
    }
}

/** Preview-only, theme-aware (each theme's own `wa`/`sms` value, not a fixed one) and
 * deliberately numberless — see AGENTS.md "Personal data": a real account's own number never
 * belongs in this repo, not even in a preview. */
@Composable
private fun MessagingAppBadgeRow() {
    val c = BrainTheme.colors
    val apps = listOf(
        MessagingApp("wa", c.wa, Icons.Rounded.Chat),
        MessagingApp("wa-2", c.wa, Icons.Rounded.Chat, index = 2),
        MessagingApp("sms", c.sms, Icons.Rounded.Sms),
        MessagingApp("sms-2", c.sms, Icons.Rounded.Sms, index = 2),
    )
    Row(horizontalArrangement = Arrangement.spacedBy(20.dp)) {
        for (app in apps) {
            Box(Modifier.size(44.dp)) {
                Box(Modifier.size(44.dp).clip(CircleShape).background(c.s2))
                MessagingAppBadge(app)
            }
        }
    }
}

@Preview(name = "MessagingAppBadge — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun MessagingAppBadgeDarkPreview() {
    BrainTheme(ThemeMode.DARK) { MessagingAppBadgeRow() }
}

@Preview(name = "MessagingAppBadge — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun MessagingAppBadgeLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { MessagingAppBadgeRow() }
}
