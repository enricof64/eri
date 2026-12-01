// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.news

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The one-line note under the header after something happened; the screen says it in its language. */
enum class NewsNote { UP, DOWN, LESS, OFFLINE, TOPICS_ERROR }

/** What ERI News shows: the feed (null = not read yet), the section chosen, the refresh in progress and the note. */
data class NewsUi(
    val snapshot: NewsSnapshot? = null,
    val filter: String? = null,
    val refreshing: Boolean = false,
    val note: NewsNote? = null,
)

/**
 * The platform's part of ERI News (SPEC 606), all optional: Android keeps the thumbnails on disk, schedules the editions, redraws the
 * widgets and opens a link in a Custom Tab; the iOS shell opens the link and nothing else.
 */
class NewsHooks(
    /** A fresh, successful load: Android syncs the thumbnails and schedules the editions here. */
    val loaded: suspend (NewsSnapshot) -> Unit = {},
    /** The feed, the filter or a story changed: Android redraws the widgets. */
    val changed: () -> Unit = {},
    /** An action was queued: Android schedules the job that sends it. */
    val flushSoon: () -> Unit = {},
    /** Opens a story's address (the story is already marked read). */
    val openUrl: (String) -> Unit = {},
)

/**
 * ERI News as Android's view model did it, without the `ViewModel` (SPEC 606): the cached feed first, a load that falls back to it
 * when the server cannot be reached, the section filter (kept), a story opened or given feedback optimistically (queued in the
 * repository, sent later), the subtopics of a section saved. The scope is the host's.
 */
class NewsController(
    private val feed: NewsFeedRepository,
    private val scope: CoroutineScope,
    private val hooks: NewsHooks = NewsHooks(),
) {
    private val _state = MutableStateFlow(NewsUi(feed.cached(), feed.filter()))
    val state: StateFlow<NewsUi> = _state.asStateFlow()
    private var started = false

    /** The first load, once. True when this call did it. */
    fun start(): Boolean {
        if (started) return false
        started = true
        load(force = false)
        return true
    }

    /** Another profile: its own cache and filter. */
    fun reset() {
        started = true
        _state.value = NewsUi(feed.cached(), feed.filter())
        load(force = false)
    }

    /** Fixed sample data, no server (the design gallery and the screenshots). */
    fun preview(snapshot: NewsSnapshot?, filter: String? = null) {
        _state.value = NewsUi(snapshot, filter)
    }

    fun load(force: Boolean, refreshServer: Boolean = false) {
        _state.update { it.copy(refreshing = true) }
        scope.launch {
            try {
                val s = feed.load(force, refreshServer)
                if (!s.failed && !s.noProfile) hooks.loaded(s)
                hooks.changed()
                _state.update { it.copy(snapshot = s, refreshing = false, note = if (s.failed && force) NewsNote.OFFLINE else null) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _state.update { it.copy(refreshing = false) }
            }
        }
    }

    fun setFilter(section: String?) {
        feed.setFilter(section)
        hooks.changed()
        _state.update { it.copy(filter = section) }
    }

    /** A story opened: read at once, the server told later, then the address. */
    fun open(storyId: Long, url: String) {
        feed.apply(storyId, NewsAction.READ)
        hooks.flushSoon()
        hooks.changed()
        hooks.openUrl(url)
        _state.update { it.copy(snapshot = feed.cached() ?: it.snapshot) }
    }

    fun feedback(storyId: Long, action: NewsAction) {
        feed.apply(storyId, action)
        hooks.flushSoon()
        hooks.changed()
        val updated = feed.cached()
        _state.update {
            it.copy(
                snapshot = updated ?: it.snapshot,
                note = when (action) {
                    NewsAction.UP -> NewsNote.UP
                    NewsAction.DOWN -> NewsNote.DOWN
                    NewsAction.LESS -> NewsNote.LESS
                    NewsAction.READ -> null
                },
            )
        }
    }

    /** The topics of [section] from the dialog's text (commas or lines). */
    fun saveTopics(section: String, text: String) {
        scope.launch {
            try {
                val topics = text.split(',', '\n').map { it.trim() }.filter { it.isNotBlank() }
                val updated = feed.saveSubtopics(section, topics)
                _state.update { it.copy(snapshot = updated ?: it.snapshot) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _state.update { it.copy(note = NewsNote.TOPICS_ERROR) }
            }
        }
    }

    fun noteShown() = _state.update { it.copy(note = null) }
}

