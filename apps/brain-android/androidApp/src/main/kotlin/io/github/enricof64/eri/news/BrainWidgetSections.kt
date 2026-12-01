// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

import kotlinx.datetime.toKotlinLocalTime
import io.github.enricof64.eri.brainshell.briefing.BriefingSnapshot
import io.github.enricof64.eri.brainshell.briefing.BriefingView
import io.github.enricof64.eri.brainshell.briefing.WidgetView
import io.github.enricof64.eri.brainshell.news.NewsPalette
import io.github.enricof64.eri.brainshell.news.NewsTokens

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.action.clickable
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyListScope
import androidx.glance.background
import androidx.glance.color.ColorProvider
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.news.NewsLastEdition
import java.time.LocalTime

/**
 * The «Briefing» and «La mia newsletter» sections of the «ERI Brain» widget
 * (SPEC §177), in the ERI News look. Every tap goes through an activity
 * ([NewsOpenActivity.linkIntent]): taps inside list items reach activities,
 * not callbacks.
 */

private fun cp(pick: (NewsTokens) -> Long): androidx.glance.unit.ColorProvider =
    ColorProvider(day = Color(pick(NewsPalette.Light)), night = Color(pick(NewsPalette.Dark)))

private const val TODAY = "brain://today"
private const val TASKS = "brain://tasks"
private const val CONTACTS = "brain://contacts"

private fun open(context: Context, link: String) = actionStartActivity(NewsOpenActivity.linkIntent(context, link))

@Composable
private fun SectionLabel(text: String) {
    Text(text, style = TextStyle(color = cp { it.accent }, fontSize = 11.sp, fontWeight = FontWeight.Bold))
}

/** The Briefing as list items; [compact] = the medium widget (fewer rows, no headings). */
fun LazyListScope.briefingItems(context: Context, brief: BriefingSnapshot?, nowMs: Long, compact: Boolean) {
    val day = brief?.day
    if (day == null) {
        item {
            Text(
                context.getString(if (brief?.noProfile == true) R.string.news_no_profile else R.string.briefing_loading),
                maxLines = 3,
                style = TextStyle(color = cp { it.text2 }, fontSize = 13.sp),
            )
        }
        return
    }
    val events = BriefingView.upcoming(day, nowMs).take(if (compact) BriefingView.MAX_EVENTS_MEDIUM else BriefingView.MAX_EVENTS_LARGE)
    val chat = day.conversationId?.let { "brain://chat/$it" } ?: "brain://eri"

    if (!compact) {
        item {
            Column(GlanceModifier.fillMaxWidth().padding(bottom = 10.dp)) {
                SectionLabel(context.getString(R.string.briefing_title).uppercase())
                Text(
                    BriefingView.dateTitle(day.date),
                    maxLines = 1,
                    style = TextStyle(color = cp { it.text }, fontSize = 21.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Serif),
                )
                day.weather?.let {
                    Text(it, maxLines = 2, style = TextStyle(color = cp { it.text2 }, fontSize = 13.sp))
                }
            }
        }
    } else if (day.weather != null) {
        item {
            Text(day.weather!!, maxLines = 1, style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp),
                modifier = GlanceModifier.padding(bottom = 6.dp))
        }
    }

    day.summary?.let { line ->
        item {
            Column(GlanceModifier.fillMaxWidth().padding(bottom = 10.dp)) {
                Row(
                    GlanceModifier.fillMaxWidth().cornerRadius(16.dp).background(cp { it.footerBg })
                        .padding(horizontal = 12.dp, vertical = 10.dp).clickable(open(context, chat)),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Image(ImageProvider(R.drawable.ic_news_orb), contentDescription = null, modifier = GlanceModifier.size(20.dp))
                    Spacer(GlanceModifier.width(10.dp))
                    Text(line, maxLines = if (compact) 2 else 3,
                        style = TextStyle(color = cp { it.footerText }, fontSize = 13.sp))
                }
            }
        }
    }

    if (events.isEmpty() && day.tasks.isEmpty() && day.birthdays.isEmpty() && day.reminders.isEmpty()) {
        item {
            Text(
                context.getString(if ("events" in day.errors) R.string.briefing_calendar_error else R.string.briefing_free),
                maxLines = 2,
                style = TextStyle(color = cp { it.text2 }, fontSize = 13.sp),
                modifier = GlanceModifier.padding(vertical = 6.dp),
            )
        }
    }

    if (events.isNotEmpty() && !compact) item { SectionLabel(context.getString(R.string.briefing_agenda)) }
    events.forEach { e -> item { EventRow(context, e, nowMs) } }

    if (day.tasks.isNotEmpty()) {
        if (!compact) item { Spacer(GlanceModifier.height(10.dp)) }
        if (!compact) item { SectionLabel(context.getString(R.string.briefing_tasks)) }
        day.tasks.take(if (compact) 2 else 6).forEach { t ->
            item {
                Row(
                    GlanceModifier.fillMaxWidth().padding(vertical = 6.dp).clickable(open(context, TASKS)),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(GlanceModifier.size(14.dp).cornerRadius(7.dp).background(if (t.overdue) cp { it.peach } else cp { it.chipBorder })) {}
                    Spacer(GlanceModifier.width(10.dp))
                    Text(t.title, maxLines = 1, modifier = GlanceModifier.defaultWeight(),
                        style = TextStyle(color = cp { it.text }, fontSize = 14.sp))
                    val tag = if (t.overdue) context.getString(R.string.briefing_overdue) else t.time
                    tag?.let {
                        Spacer(GlanceModifier.width(8.dp))
                        Text(it, maxLines = 1, style = TextStyle(color = if (t.overdue) cp { c -> c.peach } else cp { c -> c.text3 }, fontSize = 12.sp))
                    }
                }
            }
        }
        val more = day.tasksMore + (day.tasks.size - if (compact) 2 else 6).coerceAtLeast(0)
        if (more > 0) item {
            Text(context.getString(R.string.briefing_more_tasks, more), style = TextStyle(color = cp { it.text3 }, fontSize = 12.sp),
                modifier = GlanceModifier.clickable(open(context, TASKS)))
        }
    }

    val people = day.birthdays.map { b -> b.name + (b.age?.let { " ($it)" } ?: "") }
    if (people.isNotEmpty()) item {
        Row(GlanceModifier.fillMaxWidth().padding(top = 8.dp).clickable(open(context, CONTACTS)),
            verticalAlignment = Alignment.CenterVertically) {
            Text("🎂", style = TextStyle(fontSize = 14.sp))
            Spacer(GlanceModifier.width(8.dp))
            Text(context.getString(R.string.briefing_birthdays, people.joinToString(", ")), maxLines = 2,
                style = TextStyle(color = cp { it.text }, fontSize = 13.sp))
        }
    }
    day.reminders.take(if (compact) 1 else 4).forEach { r ->
        item {
            Row(GlanceModifier.fillMaxWidth().padding(top = 6.dp).clickable(open(context, TODAY)),
                verticalAlignment = Alignment.CenterVertically) {
                Text("⏰", style = TextStyle(fontSize = 13.sp))
                Spacer(GlanceModifier.width(8.dp))
                Text(r.title, maxLines = 1, style = TextStyle(color = cp { it.text2 }, fontSize = 13.sp))
            }
        }
    }
    val failed = day.errors.filter { it != "events" || events.isNotEmpty() }
    if (failed.isNotEmpty() || brief.failed) item {
        Text(context.getString(if (brief.failed) R.string.briefing_offline else R.string.briefing_partial),
            style = TextStyle(color = cp { it.text3 }, fontSize = 11.sp), modifier = GlanceModifier.padding(top = 6.dp))
    }
}

@Composable
private fun EventRow(context: Context, e: AgendaWidgetEvent, nowMs: Long) {
    val running = BriefingView.running(e, nowMs)
    Row(
        GlanceModifier.fillMaxWidth().padding(vertical = 7.dp).clickable(open(context, TODAY)),
        verticalAlignment = Alignment.Top,
    ) {
        Column(GlanceModifier.width(58.dp)) {
            Text(if (e.allDay) context.getString(R.string.briefing_all_day) else e.time.orEmpty(), maxLines = 1,
                style = TextStyle(color = if (running) cp { it.accent } else cp { it.text }, fontSize = 14.sp, fontWeight = FontWeight.Bold))
            e.endTime?.let { Text(it, maxLines = 1, style = TextStyle(color = cp { c -> c.text3 }, fontSize = 12.sp)) }
        }
        Box(GlanceModifier.width(3.dp).height(34.dp).cornerRadius(2.dp).background(if (running) cp { it.accent } else cp { it.teal })) {}
        Spacer(GlanceModifier.width(10.dp))
        Column(GlanceModifier.defaultWeight()) {
            if (running) SectionLabel(context.getString(R.string.briefing_now))
            Text(e.title, maxLines = 2, style = TextStyle(color = cp { it.text }, fontSize = 15.sp, fontWeight = FontWeight.Bold))
            e.place?.let { Text(it, maxLines = 1, style = TextStyle(color = cp { c -> c.text3 }, fontSize = 12.sp)) }
        }
    }
}

/** «La mia newsletter»: the latest edition's «Il punto», «Leggi» opens it in ERI Chat. */
fun LazyListScope.newsletterItem(context: Context, ed: NewsLastEdition?, fallbackText: String?, conversationId: String?, today: String, maxPoints: Int) {
    if (ed == null && fallbackText == null) return
    val cid = ed?.conversationId ?: conversationId
    val link = cid?.let { "brain://chat/$it" } ?: "brain://news"
    item {
        Column(GlanceModifier.fillMaxWidth().padding(top = 14.dp, bottom = 6.dp)) {
            Column(
                GlanceModifier.fillMaxWidth().cornerRadius(20.dp).background(cp { it.featured })
                    .padding(horizontal = 14.dp, vertical = 12.dp).clickable(open(context, link)),
            ) {
                Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Image(ImageProvider(R.drawable.ic_news_orb), contentDescription = null, modifier = GlanceModifier.size(22.dp))
                    Spacer(GlanceModifier.width(8.dp))
                    Column(GlanceModifier.defaultWeight()) {
                        SectionLabel(context.getString(R.string.newsletter_title).uppercase())
                        Text(ed?.let { NewsText.newsletterTitle(it, today) } ?: fallbackText.orEmpty(), maxLines = 1,
                            style = TextStyle(color = cp { it.text }, fontSize = 16.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Serif))
                    }
                    Box(
                        GlanceModifier.height(32.dp).cornerRadius(16.dp).background(cp { it.chipSelectedBg }).padding(horizontal = 12.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(context.getString(R.string.news_read),
                            style = TextStyle(color = cp { it.chipSelectedText }, fontSize = 13.sp, fontWeight = FontWeight.Bold))
                    }
                }
                ed?.points?.take(maxPoints)?.forEach { pt ->
                    Spacer(GlanceModifier.height(6.dp))
                    Text("• $pt", maxLines = 2, style = TextStyle(color = cp { it.summary }, fontSize = 13.sp))
                }
            }
        }
    }
}

/** The 2×2 widget in Briefing view: the next appointment and what else is due. */
@Composable
fun SmallBriefing(context: Context, brief: BriefingSnapshot, nowMs: Long) {
    val day = brief.day ?: return
    val next = BriefingView.next(day, nowMs)
    Column(GlanceModifier.fillMaxWidth().clickable(open(context, TODAY))) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Image(ImageProvider(R.drawable.ic_news_orb), contentDescription = "ERI", modifier = GlanceModifier.size(22.dp))
            Spacer(GlanceModifier.width(8.dp))
            Text(BriefingView.greeting(LocalTime.now().toKotlinLocalTime()),
                style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp, fontWeight = FontWeight.Bold))
        }
        Spacer(GlanceModifier.height(8.dp))
        if (next != null) {
            Text(BriefingView.whenLabel(next), maxLines = 1, style = TextStyle(color = cp { it.accent }, fontSize = 12.sp, fontWeight = FontWeight.Bold))
            Text(next.title, maxLines = 2,
                style = TextStyle(color = cp { it.text }, fontSize = 16.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Serif))
        } else {
            Text(context.getString(R.string.briefing_free), maxLines = 3,
                style = TextStyle(color = cp { it.text }, fontSize = 14.sp, fontWeight = FontWeight.Bold))
        }
        BriefingView.counts(day)?.let {
            Spacer(GlanceModifier.height(4.dp))
            Text(it, maxLines = 1, style = TextStyle(color = cp { c -> c.summary }, fontSize = 12.sp))
        }
    }
}

/** The «Briefing / Notizie» switch of the compact widget: plain clicks, outside any list. */
@Composable
fun ViewSwitch(context: Context, view: WidgetView) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        listOf(WidgetView.BRIEFING to R.string.briefing_title, WidgetView.NEWS to R.string.news_tab).forEachIndexed { i, (v, label) ->
            if (i > 0) Spacer(GlanceModifier.width(6.dp))
            val sel = v == view
            Box(
                GlanceModifier.height(30.dp).cornerRadius(15.dp)
                    .background(if (sel) cp { it.chipSelectedBg } else cp { it.buttonBg })
                    .padding(horizontal = 10.dp)
                    .clickable(actionStartActivity(NewsSectionPickerActivity.viewIntent(context, v))),
                contentAlignment = Alignment.Center,
            ) {
                Text(context.getString(label), maxLines = 1, style = TextStyle(
                    color = if (sel) cp { it.chipSelectedText } else cp { it.chipText },
                    fontSize = 12.sp, fontWeight = if (sel) FontWeight.Bold else FontWeight.Medium))
            }
        }
    }
}
