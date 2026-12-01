// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.ViewModel
import io.github.enricof64.eri.chatui.mailcard.MailCardRegistry
import io.github.enricof64.eri.chatui.mailcard.MailCardStrings
import io.github.enricof64.eri.shared.mail.MailCardApi

/**
 * Holds the chat's email-card registry (SPEC §263) across rotation and navigation: the person's edits and
 * the undo window's polling belong to the card id, not to a list item. One per profile and space.
 */
class MailCardsViewModel(api: suspend () -> MailCardApi, strings: MailCardStrings) : ViewModel() {
    val registry = MailCardRegistry(api, { kotlin.time.Clock.System.now().toEpochMilliseconds() }, strings)
}
