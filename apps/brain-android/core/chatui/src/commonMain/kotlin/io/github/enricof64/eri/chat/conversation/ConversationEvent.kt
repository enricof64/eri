// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ArtifactRef

/** One-off things the screen does (share sheet, short message). */
sealed interface ConversationEvent {
    data class Share(val title: String, val text: String) : ConversationEvent
    data class Notice(val text: String) : ConversationEvent
    /** A turn stored a version of an artifact (SPEC §18.1): wide layouts open it next to the chat. */
    data class ArtifactStored(val artifact: ArtifactRef) : ConversationEvent
    /** A cited web page (or a Brain document's own app) to open in the browser (SPEC §37.1). */
    data class OpenUrl(val url: String) : ConversationEvent
}
