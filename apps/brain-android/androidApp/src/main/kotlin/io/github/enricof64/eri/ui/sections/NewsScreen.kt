// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.news.NewsController
import io.github.enricof64.eri.brainshell.news.NewsHooks
import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.container
import io.github.enricof64.eri.news.NewsActions
import io.github.enricof64.eri.news.NewsThumbs
import io.github.enricof64.eri.news.NewsWork
import io.github.enricof64.eri.news.newsRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import io.github.enricof64.eri.brainshell.sections.NewsScreen as SharedNewsScreen

/**
 * ERI News is `:core:brainshell`'s `NewsScreen` and `NewsController` (SPEC 606); this is Android's part: the view model that holds the
 * controller over the active profile's feed and the preferences of the phone, with its hooks (thumbnails on disk, the jobs of the
 * editions, the widgets, the Custom Tab), and the two slots of the screen (the pictures, the newsletter's conversation).
 * [context] is the application context (no Activity leak).
 */
@android.annotation.SuppressLint("StaticFieldLeak")
class NewsViewModel(app: AppContainer, private val context: Context) : SectionViewModel(app) {
    val controller = NewsController(
        newsRepository(context), viewModelScope,
        NewsHooks(
            loaded = { NewsWork.afterLoad(context, it) },
            changed = { NewsWork.redrawWidgets(context) },
            flushSoon = { NewsWork.flushSoon(context) },
            openUrl = { NewsActions.openUrl(context, it) },
        ),
    )

    init { controller.start() }

    override fun onProfileChanged() = controller.reset()

    /** The parity shots: fixed sample data, no server. */
    internal fun preview(snapshot: NewsSnapshot?, filter: String? = null) = controller.preview(snapshot, filter)
}

@Composable
fun NewsScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { NewsViewModel(app, ctx.applicationContext) }
    val image: suspend (Long, Boolean) -> ImageBitmap? = remember(ctx) {
        { id, wide ->
            withContext(Dispatchers.IO) { (if (wide) NewsThumbs.loadWide(ctx, id) else NewsThumbs.load(ctx, id))?.asImageBitmap() }
        }
    }
    SharedNewsScreen(vm.controller, image, onOpenEdition = { NewsActions.openEdition(ctx, it) })
}
