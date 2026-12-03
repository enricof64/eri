// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.produceState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.wiki.AndroidWikiStorage
import io.github.enricof64.eri.wiki.MinimalWikiHost
import io.github.enricof64.eri.wiki.WikiApi
import io.github.enricof64.eri.wiki.WikiHost
import io.github.enricof64.eri.wiki.WikiIdentity
import io.github.enricof64.eri.wiki.WikiStorage
import io.github.enricof64.eri.wiki.ui.WikiSection
import io.github.enricof64.eri.wiki.wikiEnabled
import io.github.enricof64.eri.wiki.wikiEnabledCached
import io.github.enricof64.eri.wiki.wikiFor
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.brainshell.sections.ApiKnowledgeBackend
import io.github.enricof64.eri.brainshell.sections.WikiController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocEntry
import io.github.enricof64.eri.shared.model.WikiHit
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.brainshell.sections.WikiScreen as SharedWikiScreen

/** Wiki is `:core:brainshell`'s `WikiScreen` (SPEC 602); this is Android's part: the view model that holds its controller, and how a link opens. */
class WikiViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = WikiController(ApiKnowledgeBackend { repo.api() }, viewModelScope)

    init { controller.start() }
    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. [crumbs] are the names from the notebook's root down. */
    internal fun preview(
        notebooks: List<WikiNotebook>, notebook: WikiNotebook?, crumbs: List<String>, docs: List<WikiDocEntry>?,
        hits: List<WikiHit>? = null, openId: String? = null, openTitle: String = "", doc: WikiDoc? = null,
    ) = controller.preview(notebooks, notebook, crumbs, docs, hits, openId, openTitle, doc)
}

/**
 * The «Wiki» section of ERI Brain, in the place the old one had (Conoscenza): the NATIVE wiki (SPEC §806), the same module ERI Note and a
 * Work project's Wiki tab use. The SiYuan view below stays as the fallback for a server that has the native wiki off (nothing is lost);
 * while the answer is not known the section shows the cached flag, and nothing until there is one.
 */
@Composable
fun WikiScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val profile = app.profiles.state.collectAsState().value.active?.id
    if (profile == null) { LegacyWikiScreen(); return }
    val host = remember(profile) { sectionWikiHost(ctx.applicationContext, app, profile) }
    val on by produceState<Boolean?>(initialValue = if (host.wikiEnabledCached()) true else null, host) {
        value = runCatching { host.wikiEnabled() }.getOrDefault(value ?: false)
    }
    when (on) {
        true -> WikiSection(host, embedded = true)
        false -> LegacyWikiScreen()
        null -> Unit
    }
}

/** The person's whole wiki (no project filter); back is the shell's own, so «close» does nothing. */
internal fun sectionWikiHost(ctx: Context, app: BrainServices, profile: String): WikiHost = MinimalWikiHost(
    identity = object : WikiIdentity {
        override val profileId: String = profile
        override suspend fun api(): WikiApi = app.repository.wikiFor(profile)
    },
    storage = object : WikiStorage { override val cache: KeyValueStorage = AndroidWikiStorage(ctx) },
    onClose = {},
)

@Composable
fun LegacyWikiScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { WikiViewModel(app) }
    SharedWikiScreen(vm.controller, onOpenLink = { openLink(ctx, it) })
}
