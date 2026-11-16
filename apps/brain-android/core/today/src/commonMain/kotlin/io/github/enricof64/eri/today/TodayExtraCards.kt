package io.github.enricof64.eri.today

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

/** Number text with a thousands separator and an optional decimal: pure, the separators come from the language. */
internal fun groupDigits(whole: Long, sep: String): String {
    val s = abs(whole).toString()
    val out = StringBuilder()
    s.forEachIndexed { i, ch -> if (i > 0 && (s.length - i) % 3 == 0) out.append(sep); out.append(ch) }
    return (if (whole < 0) "-" else "") + out
}

/** One decimal of a percentage without `String.format`: 1.26 → "1.3" (or "1,3"). */
internal fun oneDecimal(v: Double, decimal: String): String {
    val r = (abs(v) * 10).roundToInt()
    return "${r / 10}$decimal${r % 10}"
}

@Composable
private fun Chevron() = Icon(Icons.Rounded.ChevronRight, null, tint = BrainTheme.colors.t3, modifier = Modifier.size(20.dp))

@Composable
private fun MonoMeta(text: String, color: Color = BrainTheme.colors.t3) = Text(text, style = BrainType.mono, color = color, maxLines = 1)

@Composable
private fun Empty(text: String) = Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t2)

@Composable
private fun euro(v: Double): String {
    val sep = stringResource(Res.string.today_thousands)
    val n = groupDigits(v.roundToInt().toLong(), sep)
    return stringResource(Res.string.today_money, n)
}

// ── Meteo ───────────────────────────────────────────────────────────────────

@Composable
fun WeatherCard(w: Weather) {
    val c = BrainTheme.colors
    val shortDays = stringArrayResource(Res.array.today_weekdays_short)
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Icon(weatherIcon(w.current.code, w.current.isDay), null, tint = c.t2, modifier = Modifier.size(20.dp))
            Text(
                buildAnnotatedString {
                    append(stringResource(Res.string.today_weather_title))
                    w.place?.takeIf { it.isNotBlank() }?.let { p -> withStyle(SpanStyle(color = c.t3, fontWeight = FontWeight.Normal)) { append(" · $p") } }
                },
                style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
        Spacer(Modifier.height(14.dp))
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            Text(deg(w.current.temp), style = BrainType.display.copy(fontSize = 46.sp, lineHeight = 46.sp, fontWeight = FontWeight.Light, letterSpacing = (-2).sp), color = c.t1)
            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(w.current.text.replaceFirstChar { it.uppercase() }, style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t1)
                Text(
                    stringResource(Res.string.today_weather_feels, deg(w.current.feels)) +
                        (w.current.wind?.let { " · " + stringResource(Res.string.today_weather_wind, it.roundToInt()) } ?: ""),
                    style = BrainType.meta, color = c.t3,
                )
            }
        }
        if (w.daily.isNotEmpty()) {
            Spacer(Modifier.height(14.dp))
            HorizontalDivider(thickness = 1.dp, color = c.line)
            Spacer(Modifier.height(12.dp))
            Row(Modifier.fillMaxWidth()) {
                w.daily.take(4).forEachIndexed { i, d ->
                    Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(
                            if (i == 0) stringResource(Res.string.today_short) else TodayRules.dateParts(d.date)?.let { shortDays[it.weekday] } ?: "",
                            style = BrainType.label.copy(fontSize = 11.5.sp), color = c.t3,
                        )
                        Icon(weatherIcon(d.code), null, tint = c.t2, modifier = Modifier.size(20.dp))
                        Text(
                            buildAnnotatedString { append(deg(d.max)); append(" "); withStyle(SpanStyle(color = c.t3)) { append(deg(d.min)) } },
                            style = BrainType.mono, color = c.t1,
                        )
                        d.rainPct?.takeIf { it >= 30 }?.let { Text("$it%", style = BrainType.mono.copy(fontSize = 11.sp), color = c.aqua) }
                    }
                }
            }
        }
    }
}

// ── Notifiche ───────────────────────────────────────────────────────────────

@Composable
fun NotificationsHomeCard(page: InboxPage, unread: Int, onOpen: () -> Unit) {
    if (page.results.isEmpty()) return
    val c = BrainTheme.colors
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.today_notifications_title), Icons.Rounded.Notifications) {
            if (unread > 0) MonoMeta(stringResource(Res.string.today_notifications_new, unread), c.t1)
            Chevron()
        }
        Spacer(Modifier.height(12.dp))
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            page.results.take(3).forEach { n ->
                val dot = when (n.kind) {
                    InboxCategory.BRIEFING, InboxCategory.APPROVAL -> c.amber
                    InboxCategory.REMINDER -> c.lilac
                    InboxCategory.ALERT -> c.rose
                    InboxCategory.MESSAGE, InboxCategory.JOB -> c.aqua
                }
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Box(Modifier.padding(top = 7.dp).size(6.dp).background(if (n.read) c.s3 else dot, CircleShape))
                    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text(n.title.ifBlank { n.body.take(60) }, style = BrainType.bodySmall.copy(fontSize = 13.5.sp, fontWeight = FontWeight.Medium), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (n.body.isNotBlank() && n.title.isNotBlank()) Text(n.body, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
    }
}

// ── Patrimonio ──────────────────────────────────────────────────────────────

@Composable
fun FinanceSnapshotCard(f: Finance) {
    val c = BrainTheme.colors
    val dec = stringResource(Res.string.today_decimal)
    BrainCard {
        BrainCardHeader(stringResource(Res.string.today_finance_title), Icons.Rounded.AccountBalanceWallet)
        Spacer(Modifier.height(14.dp))
        val ch = f.change30d
        val up = (ch?.delta ?: 0.0) >= 0
        val trend = if (up) c.aqua else c.rose
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(euro(f.total), style = BrainType.bigNumber, color = c.t1, maxLines = 1)
                if (ch != null) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    Icon(if (up) Icons.AutoMirrored.Rounded.TrendingUp else Icons.AutoMirrored.Rounded.TrendingDown, null, tint = trend, modifier = Modifier.size(15.dp))
                    val sign = if (ch.delta > 0) "+" else if (ch.delta < 0) "−" else ""
                    val pct = ch.pct?.let { " · " + (if (it > 0) "+" else if (it < 0) "−" else "") + oneDecimal(it, dec) + "%" } ?: ""
                    Text(sign + euro(abs(ch.delta)) + pct + " · " + stringResource(Res.string.today_finance_30d), style = BrainType.label.copy(fontSize = 12.sp), color = trend, maxLines = 1)
                }
            }
            if (f.history.size >= 2) BrainSparkline(f.history.map { it.value }, trend)
        }
    }
}

// ── Salute ──────────────────────────────────────────────────────────────────

@Composable
fun HealthSnapshotCard(h: Health) {
    val c = BrainTheme.colors
    BrainCard {
        BrainCardHeader(stringResource(Res.string.today_health_title), Icons.Rounded.Favorite)
        Spacer(Modifier.height(10.dp))
        if (h.latest.isEmpty()) Empty(stringResource(Res.string.today_health_empty))
        else Row(Modifier.fillMaxWidth()) {
            listOf(
                Triple("recovery", stringResource(Res.string.today_health_recovery), 100.0 to c.aqua),
                Triple("sleep", stringResource(Res.string.today_health_sleep), 100.0 to c.lilac),
                Triple("strain", stringResource(Res.string.today_health_strain), 21.0 to c.amber),
            ).forEach { (key, label, scale) ->
                val s = h.latest[key] ?: return@forEach
                Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    BrainRing(((s.value ?: 0.0) / scale.first).toFloat(), scale.second) {
                        Text(
                            (s.value?.let { (it * 10).roundToInt().let { r -> if (r % 10 == 0) "${r / 10}" else "${r / 10}.${r % 10}" } } ?: "—") + if (scale.first == 100.0) "%" else "",
                            style = BrainType.cardTitle.copy(fontSize = 15.sp, letterSpacing = (-0.3).sp), color = c.t1,
                        )
                    }
                    Text(label, style = BrainType.label.copy(fontSize = 12.sp), color = c.t2)
                }
            }
        }
    }
}

// ── Diario ──────────────────────────────────────────────────────────────────

@Composable
fun JournalCard(entry: JournalEntry?, onOpen: () -> Unit) {
    val c = BrainTheme.colors
    val months = stringArrayResource(Res.array.today_months_short)
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.today_journal_title), Icons.AutoMirrored.Rounded.MenuBook) {
            TodayRules.dateParts(entry?.metadata?.date)?.let { MonoMeta("${it.day} ${months[it.month - 1]}".uppercase()) }
            Chevron()
        }
        Spacer(Modifier.height(10.dp))
        if (entry == null) Empty(stringResource(Res.string.today_journal_empty))
        else {
            Text(
                entry.metadata?.analysis?.summary?.takeIf { it.isNotBlank() } ?: entry.memory,
                style = BrainType.bodySmall.copy(fontSize = 14.5.sp, lineHeight = 22.5.sp), color = c.t1, maxLines = 6, overflow = TextOverflow.Ellipsis,
            )
            entry.metadata?.analysis?.mood?.takeIf { it.isNotBlank() }?.let {
                Spacer(Modifier.height(8.dp))
                Text(it, style = BrainType.meta, color = c.t3)
            }
        }
    }
}
