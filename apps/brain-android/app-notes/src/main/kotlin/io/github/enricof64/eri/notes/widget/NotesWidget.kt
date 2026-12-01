// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.widget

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
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.updateAll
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
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import io.github.enricof64.eri.notes.MainActivity
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.notesContainer

/**
 * ERI Note's home-screen widget (SPEC §185): the active profile's notes, favourites
 * first then the latest changed, from the phone's database (works offline); a row opens
 * the note, «+» a new one. Redrawn after every change of the database (local edit or
 * sync, NotesContainer) and after a push.
 */
class NotesWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val c = context.notesContainer
        val rows: List<WidgetNote>? = c.profiles.state.value.active?.let { p ->
            NotesWidgetRows.pick(c.notesFor(p.id).store.list(), context.getString(R.string.untitled))
        }
        provideContent { GlanceTheme { Content(rows) } }
    }

    companion object {
        /** Redraws every ERI Note widget (never fails the caller). */
        suspend fun refresh(context: Context) {
            runCatching { NotesWidget().updateAll(context) }
        }
    }
}

class NotesWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NotesWidget()
}

@Composable
private fun Content(rows: List<WidgetNote>?) {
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
            Box(GlanceModifier.size(36.dp).cornerRadius(18.dp).background(GlanceTheme.colors.primary)
                .clickable(actionStartActivity(MainActivity.newNoteIntent(context))), contentAlignment = Alignment.Center) {
                Image(ImageProvider(R.drawable.ic_widget_add), context.getString(R.string.widget_new_note),
                    colorFilter = ColorFilter.tint(GlanceTheme.colors.onPrimary), modifier = GlanceModifier.size(22.dp))
            }
        }
        Spacer(GlanceModifier.size(6.dp))
        when {
            rows == null -> Text(context.getString(R.string.widget_no_profile), style = secondary, maxLines = 2)
            rows.isEmpty() -> Text(context.getString(R.string.widget_empty), style = secondary)
            else -> LazyColumn {
                items(rows, itemId = { it.localId.hashCode().toLong() }) { r ->
                    Text((if (r.favorite) "★ " else "") + r.title, maxLines = 1, style = primary,
                        modifier = GlanceModifier.fillMaxWidth().padding(vertical = 4.dp)
                            .clickable(actionStartActivity(MainActivity.openNoteIntent(context, r.localId))))
                }
            }
        }
    }
}
