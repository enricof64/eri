// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.studio

/**
 * The shared accounts a profile can write to (family projects and agents: «Belongs to»): the profile's scope minus the person
 * themself, and none inside a work space (SPEC 502; the rule Android's `MainActivity` has had since SPEC §21). Pure, tested.
 */
object SharedAccounts {
    /** [userId] is the profile's own account; when it is unknown the first user of the scope is the person. */
    fun of(scope: List<String>, userId: String?, inWorkSpace: Boolean): List<String> =
        if (inWorkSpace) emptyList() else scope.filter { it != (userId ?: scope.firstOrNull()) }
}
