// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

/**
 * Once an approval has an outcome (approved, denied, expired) its card folds to the title, the status and the summary of
 * what happened; the request itself (agent, parameters, picture, technical details) stays one tap away.
 */
object ApprovalCollapse {
    /** The request body is hidden: the card is decided and the person did not open it. */
    fun collapsed(decided: Boolean, expanded: Boolean): Boolean = decided && !expanded

    /** Offer the show/hide toggle only on a decided card that has a body to show. */
    fun canToggle(decided: Boolean, hasBody: Boolean): Boolean = decided && hasBody
}
