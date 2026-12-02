// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.wiki.WikiAssistant
import io.github.enricof64.eri.wiki.WikiHost
import io.github.enricof64.eri.wiki.WikiMedia
import io.github.enricof64.eri.wiki.WikiPicked
import io.github.enricof64.eri.wiki.WikiIdentity
import io.github.enricof64.eri.wiki.WikiNavigation
import io.github.enricof64.eri.wiki.WikiStorage

/**
 * What the platform gives ERI Note's «Wiki» section (SPEC §806.7, W10): who is asking, where the small offline cache lives, and
 * (optionally) the assistant. The section's own navigation is Notes': «close» goes back to the notes, and the system back gesture
 * is the host's ([NotesHost.BackHandler], Android). `:core:wiki` imports no Note screen; this is the only place that joins them.
 */
class NotesWiki(
    val identity: WikiIdentity,
    val storage: WikiStorage,
    val assistant: WikiAssistant = object : WikiAssistant {},
)

internal fun NotesWiki.asHost(notes: NotesHost?, tools: NoteTools?, onClose: () -> Unit): WikiHost {
    val src = this
    return object : WikiHost {
        override val identity: WikiIdentity = src.identity
        override val storage: WikiStorage = src.storage
        override val assistant: WikiAssistant = src.assistant
        // the same photo picker the notes use (Android's, iOS's), so the wiki editor adds no second one
        override val media: WikiMedia = object : WikiMedia {
            override val canPickImage: Boolean get() = tools?.canPickImage == true
            override fun pickImage(onResult: (WikiPicked?) -> Unit) {
                val t = tools
                if (t == null) onResult(null) else t.pickImage { p -> onResult(p?.let { WikiPicked(it.bytes, it.mime) }) }
            }
        }
        override val navigation: WikiNavigation = object : WikiNavigation {
            override fun close() = onClose()
            @Composable
            override fun BackHandler(enabled: Boolean, onBack: () -> Unit) { notes?.BackHandler(enabled, onBack) }
        }
    }
}

/**
 * A page asked for from outside (`brain://wiki/<page id>`, SPEC §809.5): the host sets [pageId], the app opens the Wiki section on
 * it, and the section clears it when it closes. Only an id travels; the server decides whether the person may read the page.
 */
object NotesWikiLink {
    var pageId by mutableStateOf<String?>(null)
}

/** The page id of a link `brain://wiki/<id>`, `eri-note://wiki/<id>` (ids only, 26 Crockford characters), else null. */
fun wikiPageIdOfLink(url: String): String? {
    val m = Regex("^(?:brain|eri-note|eri-chat)://wiki/([0-9A-HJKMNP-TV-Z]{26})/?$").matchEntire(url.trim()) ?: return null
    return m.groupValues[1]
}
