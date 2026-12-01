// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import io.github.enricof64.eri.tasks.MainActivity
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.data.ShoppingState
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.screens.hhmm
import io.github.enricof64.eri.tasks.domain.TaskBoard
import kotlinx.datetime.toKotlinLocalDate
import kotlinx.datetime.toKotlinTimeZone
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.tasksContainer
import java.time.ZoneId
import java.time.ZonedDateTime

/** A row of the widget (computed from the local database: works offline). */
data class WidgetTask(val localId: String, val title: String, val time: String?, val overdue: Boolean)

/**
 * «Oggi» of ERI Task: overdue and today's tasks of the active profile, a tick
 * to complete one (on the phone's database, synced later), «+» for quick add.
 * Redrawn after every local change and sync (TasksContainer.afterChange).
 */
class TodayTasksWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val c = context.tasksContainer
        val tasks = c.activeTasks()
        val rows: List<WidgetTask>? = tasks?.let { t ->
            val zone = ZoneId.systemDefault()
            val now = ZonedDateTime.now(zone)
            val hidden = t.store.meta(SyncEngine.META_HIDDEN_LISTS)?.split('\n')?.toSet().orEmpty()
            val me = t.store.meta(SyncEngine.META_ME)
            t.store.all().filter { !it.deleted && !it.fields.done && it.listId !in hidden && !TaskBoard.othersJob(it, me) }
                .mapNotNull { task ->
                    val d = Dues.parse(task.fields.due, zone.toKotlinTimeZone()) ?: return@mapNotNull null
                    val overdue = TaskBoard.isOverdue(task, kotlin.time.Instant.fromEpochMilliseconds(now.toInstant().toEpochMilli()), zone.toKotlinTimeZone())
                    if (!overdue && d.date != now.toLocalDate().toKotlinLocalDate()) return@mapNotNull null
                    Triple(task, d, overdue)
                }
                .sortedWith(compareBy({ !it.third }, { it.second.deadline().epochSeconds }))
                .map { (task, d, overdue) ->
                    WidgetTask(task.localId, task.fields.title,
                        d.time?.let { hhmm(it.hour, it.minute) }, overdue)
                }
        }
        // «🛒 N»: what is left to buy in the Mealie list (§36.10), from the phone's copy
        val toBuy = tasks?.store?.meta(ShoppingState.META_KEY)?.let { ShoppingState.decode(it) }
            ?.takeIf { it.available == true && it.server != null }?.toBuy
        provideContent { GlanceTheme { Content(rows, toBuy) } }
    }
}

class TodayTasksWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TodayTasksWidget()
}

private val TASK_ID = ActionParameters.Key<String>("local_id")

/** The tick: done on the phone's database (the sync and the redraw follow). */
class CompleteTaskAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[TASK_ID] ?: return
        context.tasksContainer.activeTasks()?.actions?.setDone(id, true)
    }
}

@Composable
private fun Content(rows: List<WidgetTask>?, toBuy: Int?) {
    val context = LocalContext.current
    val primary = TextStyle(color = GlanceTheme.colors.onSurface, fontSize = 14.sp)
    val secondary = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 12.sp)
    Column(GlanceModifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(24.dp)
        .padding(horizontal = 12.dp, vertical = 10.dp)) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(context.getString(R.string.widget_title),
                style = TextStyle(color = GlanceTheme.colors.primary, fontSize = 16.sp, fontWeight = FontWeight.Bold),
                modifier = GlanceModifier.defaultWeight().clickable(actionStartActivity(
                    android.content.Intent(context, MainActivity::class.java).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))))
            if (toBuy != null && toBuy > 0) {
                Text("🛒 $toBuy", style = TextStyle(color = GlanceTheme.colors.onSurfaceVariant, fontSize = 13.sp),
                    modifier = GlanceModifier.padding(end = 8.dp).clickable(actionStartActivity(
                        android.content.Intent(context, MainActivity::class.java).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))))
            }
            Box(GlanceModifier.size(36.dp).cornerRadius(18.dp).background(GlanceTheme.colors.primary)
                .clickable(actionStartActivity(MainActivity.quickAddIntent(context))), contentAlignment = Alignment.Center) {
                Image(ImageProvider(R.drawable.ic_widget_add), context.getString(R.string.quick_add),
                    colorFilter = ColorFilter.tint(GlanceTheme.colors.onPrimary), modifier = GlanceModifier.size(22.dp))
            }
        }
        Spacer(GlanceModifier.size(6.dp))
        when {
            rows == null -> Text(context.getString(R.string.widget_no_profile), style = secondary, maxLines = 2)
            rows.isEmpty() -> Text(context.getString(R.string.widget_empty), style = secondary)
            else -> LazyColumn {
                items(rows, itemId = { it.localId.hashCode().toLong() }) { r ->
                    Row(GlanceModifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
                        Image(ImageProvider(R.drawable.ic_widget_check), context.getString(R.string.action_done),
                            colorFilter = ColorFilter.tint(if (r.overdue) GlanceTheme.colors.error else GlanceTheme.colors.onSurfaceVariant),
                            modifier = GlanceModifier.size(22.dp).clickable(actionRunCallback<CompleteTaskAction>(actionParametersOf(TASK_ID to r.localId))))
                        Spacer(GlanceModifier.width(8.dp))
                        Text(r.title, maxLines = 1, style = primary,
                            modifier = GlanceModifier.defaultWeight().clickable(actionStartActivity(MainActivity.openTaskIntent(context, r.localId))))
                        r.time?.let { Text(it, style = if (r.overdue) TextStyle(color = GlanceTheme.colors.error, fontSize = 12.sp) else secondary) }
                    }
                }
            }
        }
    }
}
