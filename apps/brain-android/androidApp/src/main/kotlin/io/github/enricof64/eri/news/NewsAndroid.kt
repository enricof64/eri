// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

import kotlinx.datetime.toKotlinLocalTime

import io.github.enricof64.eri.brainshell.news.NewsKv
import io.github.enricof64.eri.brainshell.news.NewsAction
import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.brainshell.news.NewsRemote
import io.github.enricof64.eri.brainshell.news.NewsView
import io.github.enricof64.eri.brainshell.news.NewsFeedRepository

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Log
import androidx.core.content.edit
import androidx.core.graphics.scale
import androidx.core.net.toUri
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.ui.sections.openLink
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.time.LocalTime
import java.util.concurrent.TimeUnit

/**
 * SharedPreferences-backed key-value store for news snapshot and pending actions.
 * Same shape as PrefsWidgetStore in app-chat (MODE_PRIVATE, not backed up).
 */
class PrefsNewsKv(context: Context) : NewsKv {
    private val prefs = context.applicationContext.getSharedPreferences("eri-news", Context.MODE_PRIVATE)

    override fun get(key: String): String? = prefs.getString(key, null)

    override fun put(key: String, value: String?) {
        prefs.edit { if (value == null) remove(key) else putString(key, value) }
    }
}

/**
 * Server-side feed source: uses the active profile's SectionsApi for items, prefs, and feedback.
 * profileId returns null if no profile is active → repository returns noProfile.
 */
class ApiNewsRemote(private val app: AppContainer) : NewsRemote {
    override fun profileId(): String? = app.profiles.state.value.active?.id

    override suspend fun items() = app.sections.api().newsItems(limit = 100)

    override suspend fun prefs() = app.sections.api().newsPrefs()

    override suspend fun refresh() { app.sections.api().newsRefresh() }

    override suspend fun feedback(storyId: Long, action: String) {
        app.sections.api().newsFeedback(storyId, action)
    }

    override suspend fun setSubtopics(subtopics: Map<String, List<String>>) =
        app.sections.api().newsSetSubtopics(subtopics)
}

/**
 * Creates and returns the news feed repository for the app.
 */
fun newsRepository(context: Context): NewsFeedRepository =
    NewsFeedRepository(ApiNewsRemote(context.container), PrefsNewsKv(context))

/**
 * Manages thumbnail images on disk (`<context.filesDir>/news-thumbs/<storyId>.jpg`).
 * Downloaded from story image URLs, resized to PX×PX, saved as JPEG quality 80.
 * Errors per image are silently swallowed; CancellationException is re-thrown.
 */
object NewsThumbs {
    const val MAX = 24
    const val PX = 160
    const val MAX_BYTES = 3 * 1024 * 1024
    const val WIDE_W = 640
    const val WIDE_H = 320

    /**
     * File path for a story thumbnail.
     */
    fun file(context: Context, id: Long): File = File(File(context.filesDir, "news-thumbs"), "$id.jpg")

    /**
     * Load a thumbnail bitmap, or null if not found or decode fails.
     */
    fun load(context: Context, id: Long): Bitmap? = decode(file(context, id))

    /** The wide (2:1, [WIDE_W]×[WIDE_H]) crop for the featured story's image. */
    fun wideFile(context: Context, id: Long): File = File(File(context.filesDir, "news-thumbs"), "$id-w.jpg")

    /** The wide crop, falling back to the square thumbnail; null when neither exists. */
    fun loadWide(context: Context, id: Long): Bitmap? = decode(wideFile(context, id)) ?: load(context, id)

    private fun decode(f: File): Bitmap? =
        if (f.exists()) runCatching { BitmapFactory.decodeFile(f.absolutePath) }.getOrNull() else null

    /**
     * Ensure thumbnails are synced to disk: fetch wanted images through the server,
     * resize to PX×PX, and delete files for stories no longer present. Always runs on Dispatchers.IO.
     * Swallows exceptions per image but rethrows CancellationException.
     * Images come through the server's /v1/news/image route with the profile's token.
     */
    suspend fun sync(context: Context, s: NewsSnapshot) = withContext(Dispatchers.IO) {
        val wanted = NewsView.visible(s, null)
            .filter { it.imageUrl != null }
            .take(MAX)

        File(context.filesDir, "news-thumbs").mkdirs()
        wanted.forEach { story ->
            val f = file(context, story.id)
            val w = wideFile(context, story.id)
            if (f.exists() && w.exists()) return@forEach
            try {
                val bytes = context.container.sections.api().newsImage(story.id)
                if (bytes.size > MAX_BYTES) return@forEach
                if (!f.exists()) save(cropped(bytes, PX, PX) ?: return@forEach, f)
                if (!w.exists()) cropped(bytes, WIDE_W, WIDE_H)?.let { save(it, w) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.i("NewsThumbs", "thumbnail skipped: ${e::class.simpleName}")
            }
        }

        // Delete files for stories no longer in the snapshot
        val wantedIds = s.stories.map { it.id }.toSet()
        val thumbDir = File(context.filesDir, "news-thumbs")
        thumbDir.listFiles()?.forEach { f ->
            val storyId = f.nameWithoutExtension.substringBefore('-').toLongOrNull()
            if (storyId != null && storyId !in wantedIds) f.delete()
        }
    }
}

/** JPEG q80 through a temp file, so a half-written thumbnail is never read. */
private fun save(bmp: Bitmap, f: File) {
    val tmp = File(f.parent, "${f.name}.tmp")
    tmp.outputStream().buffered().use { bmp.compress(Bitmap.CompressFormat.JPEG, 80, it) }
    bmp.recycle()
    if (!tmp.renameTo(f)) tmp.delete()
}

/** Decoded with subsampling, scaled to cover [outW]×[outH], center-cropped to it. */
private fun cropped(bytes: ByteArray, outW: Int, outH: Int): Bitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
    if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
    var sample = 1
    while (bounds.outWidth / (sample * 2) >= outW && bounds.outHeight / (sample * 2) >= outH) sample *= 2
    val src = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
        ?: return null
    val scale = maxOf(outW.toFloat() / src.width, outH.toFloat() / src.height)
    val w = maxOf(outW, (src.width * scale).toInt())
    val h = maxOf(outH, (src.height * scale).toInt())
    val scaled = src.scale(w, h)
    if (scaled !== src) src.recycle()
    val out = Bitmap.createBitmap(scaled, (w - outW) / 2, (h - outH) / 2, outW, outH)
    if (out !== scaled) scaled.recycle()
    return out
}

/**
 * WorkManager jobs for the news feed: periodic refresh, one-time refreshes,
 * pending action flush, and edition-triggered refreshes.
 */
object NewsWork {
    private const val TAG = "NewsWork"
    private const val PERIODIC = "news-refresh"
    private const val ONCE = "news-refresh-now"
    private const val FLUSH = "news-feedback"

    private fun networkConstraints() =
        Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /**
     * Ensure the periodic refresh job is scheduled (every 30 minutes, network required).
     */
    fun ensure(context: Context) {
        val req = PeriodicWorkRequestBuilder<NewsRefreshWorker>(30, TimeUnit.MINUTES)
            .setConstraints(networkConstraints())
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            PERIODIC, ExistingPeriodicWorkPolicy.KEEP, req
        )
    }

    /**
     * Schedule a one-time refresh soon (or now), replacing any existing one-time job.
     */
    fun refreshSoon(context: Context, refreshServer: Boolean = false) {
        val data = androidx.work.Data.Builder()
            .putBoolean(NewsRefreshWorker.REFRESH_SERVER, refreshServer)
            .build()
        val req = OneTimeWorkRequestBuilder<NewsRefreshWorker>()
            .setConstraints(networkConstraints())
            .setInputData(data)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(
            ONCE, ExistingWorkPolicy.REPLACE, req
        )
    }

    /**
     * Schedule the pending feedback flush with exponential backoff (network required).
     */
    fun flushSoon(context: Context) {
        val req = OneTimeWorkRequestBuilder<NewsFeedbackWorker>()
            .setConstraints(networkConstraints())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(
            FLUSH, ExistingWorkPolicy.REPLACE, req
        )
    }

    /**
     * a disabled edition, or one without a valid time, has its job cancelled.
     * If an edition is not enabled or the time is not parseable, cancel its scheduled job.
     */
    fun scheduleEditions(context: Context, s: NewsSnapshot) {
        val now = LocalTime.now()
        s.editions.forEach { edition ->
            val name = "news-edition-${edition.key}"
            if (!edition.enabled) {
                WorkManager.getInstance(context).cancelUniqueWork(name)
                return@forEach
            }

            val mins = NewsView.minutesUntil(edition.time, now.toKotlinLocalTime(), 10) ?: run {
                WorkManager.getInstance(context).cancelUniqueWork(name)
                return@forEach
            }

            val req = OneTimeWorkRequestBuilder<NewsRefreshWorker>()
                .setInitialDelay(mins, TimeUnit.MINUTES)
                .setConstraints(networkConstraints())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                name, ExistingWorkPolicy.REPLACE, req
            )
        }
    }

    /**
     * Refresh the feed now (force = true, cache ignored) and update widget + thumbnails.
     * Returns the snapshot whether it succeeded or failed.
     */
    suspend fun refreshNow(context: Context, force: Boolean, refreshServer: Boolean): NewsSnapshot {
        val s = newsRepository(context).load(force = force, refreshServer = refreshServer)
        if (!s.failed && !s.noProfile) afterLoad(context, s)
        redrawWidgets(context)
        return s
    }

    /** What a fresh, successful load also does: the thumbnails and the jobs of the editions. */
    suspend fun afterLoad(context: Context, s: NewsSnapshot) {
        NewsThumbs.sync(context, s)
        scheduleEditions(context, s)
    }

    /**
     * Update all instances of the news widget (async, fires and forgets).
     */
    fun redrawWidgets(context: Context) {
        context.container.appScope.launch {
            try {
                NewsWidget.reload(context.applicationContext)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "widget not redrawn: ${e::class.simpleName}")
            }
        }
    }

}

/**
 * Periodic (every 30 min) and one-time news refresh worker.
 * Companion.REFRESH_SERVER input key controls whether to force a server update.
 * Always returns success; the next period retries on network failures.
 */
class NewsRefreshWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = try {
        val refreshServer = inputData.getBoolean(REFRESH_SERVER, false)
        NewsWork.refreshNow(applicationContext, force = true, refreshServer = refreshServer)
        Result.success()
    } catch (e: Exception) {
        if (e is CancellationException) throw e
        Log.w("NewsRefresh", "refresh failed: ${e::class.simpleName}")
        Result.success() // Retry on the next period
    }

    companion object {
        const val REFRESH_SERVER = "refresh_server"
    }
}

/**
 * Worker to flush pending news feedback actions to the server.
 * Retries up to 8 times on network errors, then gives up.
 */
class NewsFeedbackWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = try {
        val left = newsRepository(applicationContext).flushPending()
        if (left > 0 && runAttemptCount < 8) Result.retry() else Result.success()
    } catch (e: Exception) {
        if (e is CancellationException) throw e
        Log.w("NewsFeedback", "flush failed: ${e::class.simpleName}")
        if (runAttemptCount < 8) Result.retry() else Result.success()
    }
}

/**
 * User actions on news stories: open, feedback, or open an edition.
 */
object NewsActions {
    /** Open a story from the widget: mark as read, flush pending, redraw widgets, and open its address. */
    fun open(context: Context, storyId: Long, url: String) {
        newsRepository(context).apply(storyId, NewsAction.READ)
        NewsWork.flushSoon(context)
        NewsWork.redrawWidgets(context)
        openUrl(context, url)
    }

    /**
     * Open a story's address in a Custom Tab (the story was marked read, queued and the widgets redrawn by the controller).
     * Falls back to [openLink] on ActivityNotFoundException, and for anything that is not http(s).
     */
    fun openUrl(context: Context, url: String) {
        if (!NewsView.isWebUrl(url)) {
            openLink(context, url)
            return
        }

        try {
            androidx.browser.customtabs.CustomTabsIntent.Builder()
                .setShowTitle(true)
                .setColorScheme(androidx.browser.customtabs.CustomTabsIntent.COLOR_SCHEME_SYSTEM)
                .build()
                .apply { intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK) }
                .launchUrl(context, url.toUri())
        } catch (_: android.content.ActivityNotFoundException) {
            openLink(context, url)
        }
    }

    /**
     * Send feedback on a story: apply action, flush, redraw widgets.
     */
    fun feedback(context: Context, storyId: Long, action: NewsAction) {
        newsRepository(context).apply(storyId, action)
        NewsWork.flushSoon(context)
        NewsWork.redrawWidgets(context)
    }

    /**
     * A `brain://` link from the widget: a conversation opens in ERI Chat
     * (as [openEdition]); anything else in Second Brain itself, so another
     * ERI app never takes «Oggi» or «Task».
     */
    fun openBrainLink(context: Context, link: String) {
        if (link.startsWith("brain://chat")) {
            openEdition(context, link.removePrefix("brain://chat").trim('/').ifBlank { null })
            return
        }
        try {
            context.startActivity(
                android.content.Intent(android.content.Intent.ACTION_VIEW, link.toUri(), context,
                    io.github.enricof64.eri.MainActivity::class.java)
                    .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        } catch (_: Exception) {
            openLink(context, link)
        }
    }

    /**
     * Open an edition's conversation (or the news home if no ID).
     * Falls back to opening brain://news in the current app if the chat app is not found.
     */
    fun openEdition(context: Context, conversationId: String?) {
        val uri = if (conversationId != null) {
            "brain://chat/$conversationId".toUri()
        } else {
            "brain://news".toUri()
        }

        try {
            val intent = android.content.Intent(android.content.Intent.ACTION_VIEW, uri)
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
        } catch (_: android.content.ActivityNotFoundException) {
            // Fallback: open the news home in the current app
            try {
                val intent = android.content.Intent(
                    android.content.Intent.ACTION_VIEW,
                    "brain://news".toUri(),
                    context,
                    io.github.enricof64.eri.MainActivity::class.java
                )
                intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                context.startActivity(intent)
            } catch (_: Exception) {
                // Last resort: just open the news home as a brain:// link
                openLink(context, "brain://news")
            }
        }
    }
}
