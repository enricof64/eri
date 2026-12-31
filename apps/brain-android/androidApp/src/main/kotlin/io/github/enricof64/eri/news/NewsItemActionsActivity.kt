// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.news

import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.brainshell.news.NewsPalette
import io.github.enricof64.eri.brainshell.news.NewsTokens

import io.github.enricof64.eri.brainshell.news.NewsAction

import android.content.Context
import android.content.Intent
import android.os.Bundle
import io.github.enricof64.eri.R
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding

/**
 * Bottom sheet overlay for story actions: Open, Like, Dislike, Less.
 * Shown on a scrim background; tapping the scrim or an action closes the activity.
 */
class NewsItemActionsActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val storyId = intent.getLongExtra(EXTRA_STORY_ID, -1L)
        val title = intent.getStringExtra(EXTRA_TITLE) ?: ""
        val url = intent.getStringExtra(EXTRA_URL) ?: ""

        if (storyId < 0) {
            finish()
            return
        }

        setContent {
            NewsItemActionsSheet(this, storyId, title, url)
        }
    }

    companion object {
        private const val EXTRA_STORY_ID = "story_id"
        private const val EXTRA_TITLE = "title"
        private const val EXTRA_URL = "url"

        fun intent(context: Context, storyId: Long, title: String, url: String): Intent =
            Intent(context, NewsItemActionsActivity::class.java)
                .putExtra(EXTRA_STORY_ID, storyId)
                .putExtra(EXTRA_TITLE, title)
                .putExtra(EXTRA_URL, url)
                .setIdentifier("news-actions:$storyId")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
    }
}

@Composable
private fun NewsItemActionsSheet(
    activity: NewsItemActionsActivity,
    storyId: Long,
    title: String,
    url: String,
) {
    val tokens = NewsPalette.of(androidx.compose.foundation.isSystemInDarkTheme())

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.45f))
            .clickable(onClickLabel = "Chiudi") { activity.finish() },
    ) {
        Column(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .background(
                    color = Color(tokens.ground),
                    shape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp)
                )
                // a tap on the sheet itself does not close it
                .clickable(interactionSource = null, indication = null) {}
                .navigationBarsPadding()
                .padding(horizontal = 16.dp, vertical = 20.dp),
        ) {
            Text(
                text = title,
                fontSize = BrainFontSize.s16,
                color = Color(tokens.text),
                maxLines = 2,
                modifier = Modifier.padding(bottom = 16.dp),
            )

            ActionButton(
                label = activity.getString(R.string.news_action_open),
                tokens = tokens,
                onClick = {
                    NewsActions.open(activity, storyId, url)
                    activity.finish()
                },
            )

            ActionButton(
                label = activity.getString(R.string.news_action_up),
                tokens = tokens,
                onClick = {
                    NewsActions.feedback(activity, storyId, NewsAction.UP)
                    activity.finish()
                },
            )

            ActionButton(
                label = activity.getString(R.string.news_action_down),
                tokens = tokens,
                onClick = {
                    NewsActions.feedback(activity, storyId, NewsAction.DOWN)
                    activity.finish()
                },
            )

            ActionButton(
                label = activity.getString(R.string.news_action_less),
                tokens = tokens,
                onClick = {
                    NewsActions.feedback(activity, storyId, NewsAction.LESS)
                    activity.finish()
                },
            )
        }
    }
}

@Composable
private fun ActionButton(
    label: String,
    tokens: NewsTokens,
    onClick: () -> Unit,
) {
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .clickable(role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.CenterStart,
    ) {
        Text(
            text = label,
            fontSize = BrainFontSize.s16,
            color = Color(tokens.text),
            modifier = Modifier.padding(vertical = 12.dp),
        )
    }
}
