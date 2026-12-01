// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.wiki

import android.content.Context
import io.github.enricof64.eri.notes.BuildConfig
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.eri.AskEri
import io.github.enricof64.eri.notes.ui.NotesWiki
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.wiki.AndroidWikiStorage
import io.github.enricof64.eri.wiki.WikiApi
import io.github.enricof64.eri.wiki.WikiCache
import io.github.enricof64.eri.wiki.WikiAssistant
import io.github.enricof64.eri.wiki.WikiIdentity
import io.github.enricof64.eri.wiki.WikiPage
import io.github.enricof64.eri.wiki.WikiStorage
import io.github.enricof64.eri.wiki.wikiFor

/**
 * ERI Note's native wiki on Android (SPEC §806, W10): the profile's client, the small offline cache ([AndroidWikiStorage]), and «ask ERI about this page» through ERI Chat's composer, like the
 * notes do.
 */
fun androidNotesWiki(context: Context, app: NotesContainer, pid: String): NotesWiki = NotesWiki(
    identity = object : WikiIdentity {
        override val profileId: String = pid
        override suspend fun api(): WikiApi = app.repository.wikiFor(pid)
    },
    storage = object : WikiStorage { override val cache: KeyValueStorage = AndroidWikiStorage(context) },
    assistant = object : WikiAssistant {
        override val available: Boolean get() = AskEri.isInstalled(context, BuildConfig.CHAT_PACKAGE)
        override fun askAboutPage(page: WikiPage): Boolean {
            val draft = AskEri.draft(page.title, page.body, context.getString(R.string.ask_wiki_header), context.getString(R.string.ask_wiki_truncated))
            return AskEri.open(context, BuildConfig.CHAT_PACKAGE, draft)
        }
    },
)

/** Signing out of a profile drops the wiki pages cached for it (they are the person's text, not the next user's). */
fun clearAndroidWikiCache(context: Context, pid: String) {
    runCatching { WikiCache(AndroidWikiStorage(context), pid).clear() }
}
