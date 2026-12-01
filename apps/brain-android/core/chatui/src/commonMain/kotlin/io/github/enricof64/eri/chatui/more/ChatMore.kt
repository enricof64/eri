// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.more

import io.github.enricof64.eri.shared.history.HistoryProject

/** The pages the list's menu opens besides the chats: the archive, the trash and Settings. */
enum class ChatPage { ARCHIVED, TRASH, SETTINGS }

/** The models behind those pages (one per chat controller). */
class ChatMore(val library: ChatLibraryModel, val settings: ChatSettingsModel)

/** What the «Move to project» dialog lists: the projects, or why they could not be read. */
data class ProjectChoices(val projects: List<HistoryProject> = emptyList(), val error: String? = null) {
    /** The projects a chat can really be moved to (not the system ones, not an archived one). */
    val targets: List<HistoryProject> get() = projects.filter { !it.system && !it.archived }
}
