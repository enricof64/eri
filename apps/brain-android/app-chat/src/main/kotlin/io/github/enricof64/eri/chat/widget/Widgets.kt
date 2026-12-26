// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.widget

import io.github.enricof64.eri.shared.profile.assistantSentenceName
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.util.Log
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.Action
import androidx.glance.action.ActionParameters
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.updateAll
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import io.github.enricof64.eri.chat.BuildConfig
import io.github.enricof64.eri.chat.ChatContainer
import io.github.enricof64.eri.chat.MainActivity
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.chatContainerOrNull
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.net.AgendaApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

/** SharedPreferences behind [WidgetStore] (private, not backed up: allowBackup=false). */
class PrefsWidgetStore(context: Context) : WidgetStore {
    private val prefs = context.applicationContext.getSharedPreferences("chat-widgets", Context.MODE_PRIVATE)
    override fun get(key: String): String? = prefs.getString(key, null)
    override fun put(key: String, value: String?) {
        prefs.edit().apply { if (value == null) remove(key) else putString(key, value) }.apply()
    }
}

/** The agents of «ERI rapido»: written when the app (or the share sheet) has the agent list. */
object QuickWidgetAgents {
    fun load(context: Context): WidgetAgents = WidgetAgents.decode(PrefsWidgetStore(context).get(WidgetAgents.KEY))

    fun save(context: Context, profileId: String, agents: List<ChatAgent>) {
        val store = PrefsWidgetStore(context)
        val next = WidgetAgents.encode(WidgetAgents.of(profileId, agents))
        if (store.get(WidgetAgents.KEY) == next) return
        store.put(WidgetAgents.KEY, next)
        refresh(context)
    }

    fun clear(context: Context) {
        PrefsWidgetStore(context).put(WidgetAgents.KEY, null)
        PrefsWidgetStore(context).put(TodayWidgetRepository.KEY, null)
        refresh(context)
    }

    private fun refresh(context: Context) {
        val app = context.applicationContext
        app.chatContainer.appScope.launch {
            runCatching { QuickWidget().updateAll(app) }
            runCatching { TodayWidget().updateAll(app) }
        }
    }
}

/** «Oggi» reads the ACTIVE profile: `/v1/app/today` and `/v1/agenda/tonight`. */
class ApiTodaySource(private val app: ChatContainer) : TodaySource {
    override fun profileId(): String? = app.profiles.state.value.active?.id
    override suspend fun today() = app.repository.api().today()
    override suspend fun dinner(): String? {
        val p = app.profiles.state.value.active ?: return null
        val token = app.profiles.token(p.id) ?: return null
        return AgendaApi(p.serverUrl, token, app.http).tonight()?.dinner
    }
}

private fun todayRepository(context: Context) =
    TodayWidgetRepository(ApiTodaySource(context.chatContainer), PrefsWidgetStore(context))

// ── «ERI rapido» ────────────────────────────────────────────────────────────

/**
 * Mic (the Assist pill of Second Brain when it is installed, else ERI Chat's
 * voice mode), «Chiedi a ERI…» (a new chat, keyboard up) and up to three
 * recent agents. 2x1 → 4x2.
 */
class QuickWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Responsive(setOf(SMALL, WIDE, TALL))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val active = context.chatContainer.profiles.state.value.active?.id
        val agents = QuickWidgetAgents.load(context).takeIf { it.profileId == active }?.agents.orEmpty()
        val mic = micAction(context)
        provideContent { GlanceTheme { QuickContent(agents, mic) } }
    }

    companion object {
        val SMALL = DpSize(110.dp, 48.dp)
        val WIDE = DpSize(250.dp, 48.dp)
        val TALL = DpSize(250.dp, 110.dp)
    }
}

class QuickWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = QuickWidget()
}

/** The Assist pill: Second Brain's launcher activity when it is there (signature permission), else our voice mode. */
private fun micAction(context: Context): Action {
    val assist = Intent(ACTION_START_ASSIST)
        .setComponent(ComponentName(BuildConfig.SECOND_BRAIN_PACKAGE, SECOND_BRAIN_ASSIST))
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    val found = runCatching { context.packageManager.resolveActivity(assist, PackageManager.MATCH_DEFAULT_ONLY) != null }.getOrDefault(false)
    if (found) return actionStartActivity(assist)
    Log.i("ChatWidget", "Second Brain not installed: the mic opens ERI Chat's voice mode")
    return actionStartActivity(MainActivity.newChatIntent(context, voice = true).setIdentifier("widget:voice"))
}

/** Second Brain's trampoline (androidApp `assist.AssistLaunchActivity`). */
const val ACTION_START_ASSIST = "io.github.enricof64.eri.action.START_ASSIST"
private const val SECOND_BRAIN_ASSIST = "io.github.enricof64.eri.assist.AssistLaunchActivity"

@Composable
private fun QuickContent(agents: List<WidgetAgent>, mic: Action) {
    val context = LocalContext.current
    // Glance has no CompositionLocal of ours: the name is read from the profile (per person, cached from /v1/me)
    val aName = (context.chatContainerOrNull?.profiles?.assistantSentenceName() ?: "ERI")
    val size = LocalSize.current
    val ask = actionStartActivity(MainActivity.newChatIntent(context).setIdentifier("widget:ask"))
    Column(
        GlanceModifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(24.dp).padding(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Box(
                GlanceModifier.defaultWeight().height(44.dp).cornerRadius(22.dp).background(GlanceTheme.colors.secondaryContainer)
                    .clickable(ask).padding(horizontal = 14.dp),
                contentAlignment = Alignment.CenterStart,
            ) {
                Text(
                    context.getString(if (size.width < QuickWidget.WIDE.width) R.string.widget_ask_short else R.string.widget_ask, aName),
                    maxLines = 1,
                    style = TextStyle(color = GlanceTheme.colors.onSecondaryContainer, fontSize = 15.sp),
                )
            }
            if (size.width >= QuickWidget.WIDE.width && size.height < QuickWidget.TALL.height) {
                agents.take(2).forEach { a ->
                    Spacer(GlanceModifier.width(6.dp))
                    AgentBubble(context, a)
                }
            }
            Spacer(GlanceModifier.width(6.dp))
            Box(
                GlanceModifier.size(44.dp).cornerRadius(22.dp).background(GlanceTheme.colors.primary).clickable(mic),
                contentAlignment = Alignment.Center,
            ) {
                Image(ImageProvider(R.drawable.ic_widget_mic), context.getString(R.string.widget_mic, aName),
                    colorFilter = ColorFilter.tint(GlanceTheme.colors.onPrimary), modifier = GlanceModifier.size(24.dp))
            }
        }
        if (size.height >= QuickWidget.TALL.height) {
            Spacer(GlanceModifier.height(8.dp))
            Row(GlanceModifier.fillMaxWidth()) {
                if (agents.isEmpty()) {
                    Text(context.getString(R.string.widget_no_agents), maxLines = 2,
                        style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 13.sp))
                }
                agents.forEachIndexed { i, a ->
                    if (i > 0) Spacer(GlanceModifier.width(6.dp))
                    Box(
                        GlanceModifier.defaultWeight().height(40.dp).cornerRadius(20.dp).background(GlanceTheme.colors.surfaceVariant)
                            .clickable(agentAction(context, a)).padding(horizontal = 10.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(listOfNotNull(a.emoji, a.name).joinToString(" "), maxLines = 1,
                            style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 13.sp))
                    }
                }
            }
        }
    }
}

@Composable
private fun AgentBubble(context: Context, a: WidgetAgent) {
    Box(
        GlanceModifier.size(44.dp).cornerRadius(22.dp).background(GlanceTheme.colors.surfaceVariant).clickable(agentAction(context, a)),
        contentAlignment = Alignment.Center,
    ) {
        Text(a.emoji ?: a.name.take(1).uppercase(), maxLines = 1, style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 18.sp))
    }
}

private fun agentAction(context: Context, a: WidgetAgent): Action =
    actionStartActivity(MainActivity.newChatIntent(context, agentId = a.id).setIdentifier("widget:agent:${a.id}"))

// ── «Oggi» ──────────────────────────────────────────────────────────────────

/**
 * Next events, tasks due and tonight's dinner of the active profile. Drawn
 * from the cache at once, refreshed when older than 15 minutes (the system
 * asks every 30, `updatePeriodMillis`) or with the refresh button. Tap → ERI Chat.
 */
class TodayWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Responsive(setOf(SMALL, LARGE))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val repo = todayRepository(context)
        val glance = withTimeoutOrNull(LOAD_TIMEOUT_MS) { repo.load() } ?: repo.cached()
        provideContent { GlanceTheme { TodayContent(glance) } }
    }

    companion object {
        val SMALL = DpSize(110.dp, 48.dp)
        val LARGE = DpSize(250.dp, 110.dp)
        const val LOAD_TIMEOUT_MS = 15_000L
    }
}

class TodayWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TodayWidget()
}

class RefreshTodayAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        withTimeoutOrNull(TodayWidget.LOAD_TIMEOUT_MS) { todayRepository(context).load(force = true) }
        TodayWidget().update(context, glanceId)
    }
}

@Composable
private fun TodayContent(g: TodayGlance?) {
    val context = LocalContext.current
    val size = LocalSize.current
    val open = actionStartActivity(Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    val primary = TextStyle(color = GlanceTheme.colors.onSurface, fontSize = 14.sp)
    val secondary = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 12.sp)
    Column(
        GlanceModifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(24.dp)
            .padding(horizontal = 14.dp, vertical = 10.dp).clickable(open),
    ) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(context.getString(R.string.widget_today_title), style = TextStyle(color = GlanceTheme.colors.primary, fontSize = 15.sp, fontWeight = FontWeight.Bold))
            Spacer(GlanceModifier.width(6.dp))
            Text(dayLabel(g?.date) + if (g?.failed == true) " · " + context.getString(R.string.widget_today_offline) else "",
                maxLines = 1, style = secondary, modifier = GlanceModifier.defaultWeight())
            Image(ImageProvider(R.drawable.ic_widget_refresh), context.getString(R.string.widget_refresh),
                colorFilter = ColorFilter.tint(GlanceTheme.colors.onSurfaceVariant),
                modifier = GlanceModifier.size(20.dp).clickable(actionRunCallback<RefreshTodayAction>()))
        }
        Spacer(GlanceModifier.height(4.dp))
        when {
            g == null -> Text(context.getString(R.string.widget_today_loading), style = secondary)
            g.noProfile -> Text(context.getString(R.string.widget_today_no_profile), style = secondary, maxLines = 2)
            size.height < LARGE_HEIGHT -> {
                // 2x1 / 4x1: the next thing, then a one-line summary
                val next = g.events.firstOrNull()
                Text(next?.let { line(context, it) } ?: context.getString(R.string.widget_today_no_events), maxLines = 1, style = primary)
            }
            else -> Column(GlanceModifier.fillMaxWidth().fillMaxHeight()) {
                if (g.events.isEmpty()) Text(context.getString(R.string.widget_today_no_events), style = secondary, maxLines = 1)
                g.events.forEach { e -> Text(line(context, e), maxLines = 1, style = primary) }
                if (g.tasks.isNotEmpty()) {
                    Spacer(GlanceModifier.height(4.dp))
                    g.tasks.forEach { t ->
                        Text((if (t.overdue) "⚠ " else "☐ ") + t.title, maxLines = 1, style = primary)
                    }
                    if (g.tasksMore > 0) Text(context.getString(R.string.widget_today_more_tasks, g.tasksMore), style = secondary, maxLines = 1)
                }
                g.dinner?.let { d ->
                    Spacer(GlanceModifier.height(4.dp))
                    Text("🍽 " + d.ifEmpty { context.getString(R.string.widget_today_no_dinner) }, maxLines = 1, style = secondary)
                }
            }
        }
    }
}

private val LARGE_HEIGHT = 100.dp

private fun line(context: Context, e: GlanceEvent) = (e.time ?: context.getString(R.string.widget_today_all_day)) + "  " + e.title

private fun dayLabel(date: String?): String =
    runCatching { LocalDate.parse(date).format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM)) }.getOrDefault("")
