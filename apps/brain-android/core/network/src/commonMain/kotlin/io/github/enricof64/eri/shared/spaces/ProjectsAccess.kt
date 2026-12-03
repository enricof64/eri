// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.spaces

/**
 * Projects and tickets of the person's work spaces are a normal section of ERI Brain (SPEC 834; the «Modalità Lavoro» lens and the
 * «ERI Work» launcher icon are gone). No space is ever «entered»: each project, ticket or view names its own (SPEC §131).
 * Pure rules, unit-tested.
 */
object ProjectsAccess {
    /** The Progetti section exists only with spaces on and at least one work space. */
    fun available(s: SpaceSnapshot): Boolean = SpaceRules.workSpaces(s).isNotEmpty()

    /** What a deep link's `?space=` / `brain://work/…` target does. */
    enum class Link { OPEN, UNAVAILABLE }

    /**
     * Progetti opens (the target shows in its own space) when the person has a work space and, if the link names one, it is theirs;
     * a space they do not have, or no work space at all, is refused and nothing changes.
     */
    fun forLink(space: String?, s: SpaceSnapshot): Link = when {
        !available(s) -> Link.UNAVAILABLE
        !SpaceRules.isWorkId(space) -> Link.OPEN
        SpaceRules.workSpaces(s).any { it.id == space } -> Link.OPEN
        else -> Link.UNAVAILABLE
    }
}
