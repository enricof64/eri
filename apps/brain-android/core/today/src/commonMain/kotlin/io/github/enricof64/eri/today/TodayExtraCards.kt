// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.today

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.automirrored.rounded.TrendingDown
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AcUnit
import androidx.compose.material.icons.rounded.AccountBalanceWallet
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Cloud
import androidx.compose.material.icons.rounded.Dehaze
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.NightsStay
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Thunderstorm
import androidx.compose.material.icons.rounded.Umbrella
import androidx.compose.material.icons.rounded.WbCloudy
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.MyLocation
import io.github.enricof64.eri.shared.model.CurrentLocation
import io.github.enricof64.eri.ui.components.SkeletonLine
import kotlin.math.roundToLong
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.today.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.BrainRing
import io.github.enricof64.eri.ui.components.BrainSparkline
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource
import kotlin.math.abs
import kotlin.math.roundToInt

/** Icon of the weather from the WMO code of Open-Meteo: the mapping of Android's `weatherIcon`. */
fun weatherIcon(code: Int?, isDay: Boolean = true): ImageVector = when (code) {
    null -> Icons.Rounded.Cloud
    0, 1 -> if (isDay) Icons.Rounded.WbSunny else Icons.Rounded.NightsStay
    2 -> Icons.Rounded.WbCloudy
    3 -> Icons.Rounded.Cloud
    45, 48 -> Icons.Rounded.Dehaze
    in 71..77, 85, 86 -> Icons.Rounded.AcUnit
    in 95..99 -> Icons.Rounded.Thunderstorm
    else -> Icons.Rounded.Umbrella
}

/** «21°» from a temperature; a dash when the server has none. */
internal fun deg(v: Double?): String = v?.let { "${it.roundToInt()}°" } ?: "—"

/** Dot colour of a notification by category (accents for data only). */
fun notificationColor(cat: InboxCategory, p: BrainPalette): Color = when (cat) {
    InboxCategory.BRIEFING -> p.amber
    InboxCategory.REMINDER -> p.lilac
    InboxCategory.ALERT -> p.rose
    InboxCategory.MESSAGE -> p.aqua
    InboxCategory.APPROVAL -> p.amber
    InboxCategory.JOB -> p.aqua
}

@Composable
private fun Chevron() = Icon(Icons.Rounded.ChevronRight, null, tint = BrainTheme.colors.t3, modifier = Modifier.size(20.dp))

@Composable
internal fun MonoMeta(text: String, color: Color = BrainTheme.colors.t3) = Text(text, style = BrainType.mono, color = color, maxLines = 1)

@Composable
internal fun Empty(text: String) = Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t2)

/** One failed section of a card: the red icon and what the server said. */
@Composable
internal fun SectionFailure(error: String) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Icon(Icons.Rounded.ErrorOutline, null, tint = BrainTheme.colors.rose, modifier = Modifier.size(16.dp))
        Text(stringResource(Res.string.card_section_unavailable, error), style = BrainType.meta, color = BrainTheme.colors.t2, maxLines = 3, overflow = TextOverflow.Ellipsis)
    }
}

/** What a card under the day gets: the value, or why there is none yet (loading, failed). */
@Composable
private fun <T> ExtraBody(e: Extra<T>, content: @Composable (T) -> Unit) {
    val v = e.value
    when {
        v != null -> content(v)
        e.loading -> Column(verticalArrangement = Arrangement.spacedBy(8.dp)) { SkeletonLine(0.6f, height = 22.dp); SkeletonLine(0.85f) }
        else -> Text(stringResource(Res.string.card_unavailable, e.error ?: stringResource(Res.string.card_error_generic)), style = BrainType.meta, color = BrainTheme.colors.t2, maxLines = 3, overflow = TextOverflow.Ellipsis)
    }
}

// ── Meteo ───────────────────────────────────────────────────────────────────

@Composable
fun WeatherCard(e: Extra<Weather>, formats: TodayFormats = CommonTodayFormats) {
    val c = BrainTheme.colors
    val w = e.value
    val weatherTitle = stringResource(Res.string.card_weather)
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Icon(weatherIcon(w?.current?.code, w?.current?.isDay ?: true), null, tint = c.t2, modifier = Modifier.size(20.dp))
            Text(
                buildAnnotatedString {
                    append(weatherTitle)
                    w?.place?.let { p -> withStyle(SpanStyle(color = c.t3, fontWeight = FontWeight.Normal)) { append(" · $p") } }
                },
                style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
        Spacer(Modifier.height(14.dp))
        ExtraBody(e) { wx ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                Text(deg(wx.current.temp), style = BrainType.display.copy(fontSize = BrainFontSize.s46, lineHeight = 46.sp, fontWeight = FontWeight.Light, letterSpacing = (-2).sp), color = c.t1)
                Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(wx.current.text.replaceFirstChar { it.uppercase() }, style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t1)
                    Text(
                        stringResource(Res.string.card_weather_feels, deg(wx.current.feels)) +
                            (wx.current.wind?.let { " · " + stringResource(Res.string.card_weather_wind, it.roundToInt()) } ?: ""),
                        style = BrainType.meta, color = c.t3,
                    )
                }
            }
            if (wx.daily.isNotEmpty()) {
                Spacer(Modifier.height(14.dp))
                HorizontalDivider(thickness = 1.dp, color = c.line)
                Spacer(Modifier.height(12.dp))
                Row(Modifier.fillMaxWidth()) {
                    wx.daily.take(4).forEachIndexed { i, d ->
                        Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(
                                if (i == 0) stringResource(Res.string.today_short) else formats.shortWeekday(d.date),
                                style = BrainType.label.copy(fontSize = BrainFontSize.s11_5), color = c.t3,
                            )
                            Icon(weatherIcon(d.code), null, tint = c.t2, modifier = Modifier.size(20.dp))
                            Text(
                                buildAnnotatedString { append(deg(d.max)); append(" "); withStyle(SpanStyle(color = c.t3, fontWeight = FontWeight.Normal)) { append(deg(d.min)) } },
                                style = BrainType.mono, color = c.t1,
                            )
                            d.rainPct?.takeIf { it >= 30 }?.let { Text("$it%", style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.aqua) }
                        }
                    }
                }
            }
        }
    }
}

// ── Notifiche ───────────────────────────────────────────────────────────────

@Composable
fun NotificationsHomeCard(e: Extra<InboxPage>, unread: Int, onOpen: () -> Unit) {
    val page = e.value
    if (e.hidden || (page != null && page.results.isEmpty())) return
    val c = BrainTheme.colors
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.nav_notifications), Icons.Rounded.Notifications) {
            if (unread > 0) MonoMeta(stringResource(Res.string.card_notif_new, unread), c.t1)
            Chevron()
        }
        Spacer(Modifier.height(12.dp))
        ExtraBody(e) { p ->
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                p.results.take(3).forEach { n ->
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Box(Modifier.padding(top = 7.dp).size(6.dp).background(if (n.read) c.s3 else notificationColor(n.kind, c), CircleShape))
                        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Text(n.title.ifBlank { n.body.take(60) }, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5, fontWeight = FontWeight.Medium), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (n.body.isNotBlank() && n.title.isNotBlank()) Text(n.body, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
        }
    }
}

// ── Patrimonio ──────────────────────────────────────────────────────────────

/** [onOpen] null = the card is not a link (iOS); non-null = a tap opens Finanza and a chevron says so (Android). */
@Composable
fun FinanceSnapshotCard(e: Extra<Finance>, onOpen: (() -> Unit)? = null, formats: TodayFormats = CommonTodayFormats) {
    if (e.hidden) return
    val c = BrainTheme.colors
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.card_net_worth), Icons.Rounded.AccountBalanceWallet) { if (onOpen != null) Chevron() }
        Spacer(Modifier.height(14.dp))
        ExtraBody(e) { f ->
            val ch = f.change30d
            val up = (ch?.delta ?: 0.0) >= 0
            val trend = if (up) c.aqua else c.rose
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(formats.money(f.total), style = BrainType.bigNumber, color = c.t1, maxLines = 1)
                    if (ch != null) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        Icon(if (up) Icons.AutoMirrored.Rounded.TrendingUp else Icons.AutoMirrored.Rounded.TrendingDown, null, tint = trend, modifier = Modifier.size(15.dp))
                        Text(
                            formats.signedMoney(ch.delta) + (ch.pct?.let { " · ${formats.signedPercent(it)}" } ?: "") + " · " + stringResource(Res.string.card_30_days),
                            style = BrainType.label.copy(fontSize = BrainFontSize.s12), color = trend, maxLines = 1,
                        )
                    } else f.asOf?.let { Text(stringResource(Res.string.card_as_of, formats.relativeDay(it)), style = BrainType.meta, color = c.t3) }
                }
                if (f.history.size >= 2) BrainSparkline(f.history.map { it.value }, trend)
            }
        }
    }
}

// ── Salute ──────────────────────────────────────────────────────────────────

/** The three rings of Oggi: recovery (aqua), sleep (lilac), strain (amber), theme-aware. */
@Composable
fun HealthSnapshotCard(e: Extra<Health>, onOpen: (() -> Unit)? = null, formats: TodayFormats = CommonTodayFormats) {
    if (e.hidden) return
    val c = BrainTheme.colors
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.today_health_title), Icons.Rounded.Favorite) { if (onOpen != null) Chevron() }
        Spacer(Modifier.height(10.dp))
        ExtraBody(e) { h ->
            if (h.latest.isEmpty()) Empty(stringResource(Res.string.card_health_empty))
            else Row(Modifier.fillMaxWidth()) {
                listOf(
                    Triple("recovery", stringResource(Res.string.card_recovery), 100.0 to c.aqua),
                    Triple("sleep", stringResource(Res.string.card_sleep), 100.0 to c.lilac),
                    Triple("strain", stringResource(Res.string.card_strain), 21.0 to c.amber),
                ).forEach { (key, label, scale) ->
                    val s = h.latest[key] ?: return@forEach
                    Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        BrainRing(((s.value ?: 0.0) / scale.first).toFloat(), scale.second) {
                            Text(
                                formats.score(s.value) + if (scale.first == 100.0) "%" else "",
                                style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s15, letterSpacing = (-0.3).sp), color = c.t1,
                            )
                        }
                        Text(label, style = BrainType.label.copy(fontSize = BrainFontSize.s12), color = c.t2)
                    }
                }
            }
        }
    }
}

// ── Diario ──────────────────────────────────────────────────────────────────

/**
 * [entry] null with no [error] = «no page yet». [chevron]: Android's card is a link without the arrow (the date takes its place).
 */
@Composable
fun JournalCard(
    entry: JournalEntry?,
    onOpen: (() -> Unit)?,
    modifier: Modifier = Modifier,
    error: String? = null,
    chevron: Boolean = onOpen != null,
    formats: TodayFormats = CommonTodayFormats,
) {
    val c = BrainTheme.colors
    BrainCard(modifier = modifier, onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.today_journal_title), Icons.AutoMirrored.Rounded.MenuBook) {
            if (entry != null) formats.journalDate(entry.metadata?.date)?.let { MonoMeta(it) }
            if (chevron) Chevron()
        }
        Spacer(Modifier.height(10.dp))
        when {
            error != null -> SectionFailure(error)
            entry == null -> Empty(stringResource(Res.string.card_journal_empty))
            else -> {
                Text(
                    entry.metadata?.analysis?.summary?.takeIf { it.isNotBlank() } ?: entry.memory,
                    style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s14_5, lineHeight = 22.5.sp), color = c.t1, maxLines = 6, overflow = TextOverflow.Ellipsis,
                )
                entry.metadata?.analysis?.mood?.takeIf { it.isNotBlank() }?.let {
                    Spacer(Modifier.height(8.dp))
                    Text(it, style = BrainType.meta, color = c.t3)
                }
            }
        }
    }
}

// ── Posizione (Android's Oggi; iOS has no location card yet) ────────────────

/** «45.7578, 4.8320»: four decimals, a dot, in every language (a coordinate, not prose). */
internal fun coordinate(lat: Double, lon: Double): String = "${fixed4(lat)}, ${fixed4(lon)}"

private fun fixed4(v: Double): String {
    val r = (abs(v) * 10_000).roundToLong()
    return (if (v < 0 && r != 0L) "-" else "") + "${r / 10_000}.${(r % 10_000).toString().padStart(4, '0')}"
}

@Composable
fun LocationCard(e: Extra<CurrentLocation>, onOpen: (() -> Unit)? = null) {
    if (e.hidden || (e.value != null && e.value?.found != true)) return
    val c = BrainTheme.colors
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.card_location), Icons.Rounded.MyLocation) { if (onOpen != null) Chevron() }
        Spacer(Modifier.height(10.dp))
        ExtraBody(e) { l ->
            Text(
                l.place?.takeIf { it.isNotBlank() } ?: coordinate(l.lat ?: 0.0, l.lon ?: 0.0),
                style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
            l.ageHuman?.let { Text(stringResource(Res.string.card_updated, it), style = BrainType.meta, color = c.t3) }
        }
    }
}
