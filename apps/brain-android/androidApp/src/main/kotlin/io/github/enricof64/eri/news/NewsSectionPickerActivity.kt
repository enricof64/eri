// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.news

import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.brainshell.briefing.WidgetView
import io.github.enricof64.eri.brainshell.news.NewsPalette
import io.github.enricof64.eri.brainshell.news.NewsTokens

import io.github.enricof64.eri.brainshell.news.NewsView

import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.Icon
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.R
import kotlinx.coroutines.launch

/**
 * The widget's «Altre ▾» chip: every section in a bottom sheet; the chosen one becomes the widget's filter.
 * Shown on a translucent scrim; tapping outside the dialog closes it.
 */
class NewsSectionPickerActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // A section chip of the widget: apply it and close, no UI. Chips use this
        // activity rather than actionRunCallback, whose taps never reached the
        // callback on the phone while this activity's did.
        // The compact widget's «Briefing / Notizie» switch: remember it, redraw, close.
        intent.getStringExtra(EXTRA_VIEW)?.let { v ->
            WidgetView.entries.firstOrNull { it.name == v }?.let { widgetViews(this).choose(it) }
            lifecycleScope.launch {
                NewsWidget.reload(this@NewsSectionPickerActivity)
                finish()
            }
            return
        }
        if (intent.hasExtra(EXTRA_SECTION)) {
            val section = intent.getStringExtra(EXTRA_SECTION)?.ifBlank { null }
            newsRepository(this).setFilter(section)
            lifecycleScope.launch {
                NewsWidget.reload(this@NewsSectionPickerActivity)
                finish()
            }
            return
        }

        setContent {
            NewsSectionPickerSheet(this)
        }
    }

    companion object {
        private const val EXTRA_SECTION = "news_section"
        private const val EXTRA_VIEW = "widget_view"

        /** Show [view] on the compact widget (until the next morning, if «Briefing al mattino» is on). */
        fun viewIntent(context: Context, view: WidgetView): Intent =
            Intent(context, NewsSectionPickerActivity::class.java)
                .setIdentifier("widget-view:${view.name}")
                .putExtra(EXTRA_VIEW, view.name)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)

        /** Set the widget's filter to [section] ("" = «Per te») and close at once. */
        fun applyIntent(context: Context, section: String): Intent =
            Intent(context, NewsSectionPickerActivity::class.java)
                .setIdentifier("news-filter:$section")
                .putExtra(EXTRA_SECTION, section)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)

        fun intent(context: Context): Intent =
            Intent(context, NewsSectionPickerActivity::class.java)
                .setIdentifier("news-sections")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
    }
}

@Composable
private fun NewsSectionPickerSheet(activity: NewsSectionPickerActivity) {
    val tokens = NewsPalette.of(androidx.compose.foundation.isSystemInDarkTheme())
    val repo = newsRepository(activity)
    val snapshot = repo.cached()
    val currentFilter = repo.filter()
    val choices = if (snapshot != null) NewsView.filterChoices(snapshot) else emptyList()
    val views = widgetViews(activity)
    var morning by remember { mutableStateOf(views.state().morningAuto) }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.45f))
            .clickable { activity.finish() },
    ) {
        Column(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .background(
                    color = Color(tokens.ground),
                    shape = androidx.compose.foundation.shape.RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp)
                )
                .clickable(interactionSource = null, indication = null) {}
                .navigationBarsPadding()
                .padding(horizontal = 16.dp, vertical = 20.dp),
        ) {
            Text(
                text = activity.getString(R.string.news_sections_title),
                fontSize = BrainFontSize.s16,
                color = Color(tokens.text),
                modifier = Modifier.padding(bottom = 16.dp),
            )

            // SPEC §177: the compact widget opens on the Briefing in the morning
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp)
                    .clickable(role = Role.Switch) {
                        morning = !morning
                        views.setMorningAuto(morning)
                        activity.lifecycleScope.launch { NewsWidget.reload(activity) }
                    },
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = activity.getString(R.string.briefing_morning_auto),
                    fontSize = BrainFontSize.s16,
                    color = Color(tokens.text),
                    modifier = Modifier.weight(1f),
                )
                Switch(checked = morning, onCheckedChange = null)
            }
            LazyColumn(Modifier.heightIn(max = 400.dp)) {
                // "Per te" section
                item {
                    SectionPickerItem(
                        label = activity.getString(R.string.news_for_you),
                        isSelected = currentFilter == null,
                        tokens = tokens,
                        onClick = {
                            repo.setFilter(null)
                            activity.lifecycleScope.launch {
                                NewsWidget.reload(activity)
                                activity.finish()
                            }
                        },
                    )
                }

                // Section choices
                items(choices) { choice ->
                    SectionPickerItem(
                        label = choice,
                        isSelected = choice.equals(currentFilter, ignoreCase = true),
                        tokens = tokens,
                        onClick = {
                            repo.setFilter(choice)
                            activity.lifecycleScope.launch {
                                NewsWidget.reload(activity)
                                activity.finish()
                            }
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun SectionPickerItem(
    label: String,
    isSelected: Boolean,
    tokens: NewsTokens,
    onClick: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .clickable(role = Role.Button, onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            fontSize = BrainFontSize.s16,
            color = Color(tokens.text),
            modifier = Modifier
                .padding(vertical = 12.dp)
                .weight(1f),
        )

        if (isSelected) {
            Icon(
                Icons.Rounded.Check,
                contentDescription = null,
                tint = Color(tokens.accent),
                modifier = Modifier.padding(start = 8.dp),
            )
        }
    }
}
