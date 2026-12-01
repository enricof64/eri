// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity

/**
 * Trampoline activity that handles a tap on a news story from the home-screen widget.
 * Starts the story-open flow (mark as read, open in Custom Tabs) and finishes immediately.
 * No UI; used via actionStartActivity since widgets cannot start broadcasts on Android 12+.
 */
class NewsOpenActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        intent.getStringExtra(EXTRA_LINK)?.let { link ->
            NewsActions.openBrainLink(this, link)
            finish()
            return
        }
        val storyId = intent.getLongExtra(EXTRA_STORY_ID, -1L)
        val url = intent.getStringExtra(EXTRA_URL) ?: ""

        if (storyId >= 0) {
            NewsActions.open(this, storyId, url)
        }

        finish()
    }

    companion object {
        private const val EXTRA_STORY_ID = "story_id"
        private const val EXTRA_URL = "url"
        private const val EXTRA_LINK = "brain_link"

        /** A `brain://` link of the widget (Briefing, newsletter): opened in the right app. */
        fun linkIntent(context: Context, link: String): Intent =
            Intent(context, NewsOpenActivity::class.java)
                .putExtra(EXTRA_LINK, link)
                .setIdentifier("link:$link")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)

        /**
         * Create an intent to open a story from the widget.
         */
        fun intent(context: Context, storyId: Long, url: String): Intent =
            Intent(context, NewsOpenActivity::class.java)
                .putExtra(EXTRA_STORY_ID, storyId)
                .putExtra(EXTRA_URL, url)
                .setIdentifier("news:$storyId")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
    }
}
