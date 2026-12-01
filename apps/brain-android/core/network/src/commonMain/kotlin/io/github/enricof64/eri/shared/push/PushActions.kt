// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.push

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.profile.ProfileStore
import kotlinx.coroutines.CancellationException

/**
 * What an iOS app does for a push, in common code so it can be tested without a Mac (SPEC §792). The Swift side
 * (`apps/brain-ios/Shared/EriPush.swift`) only hands over ids; the network is here. A phone can hold several profiles
 * (several servers) and the push does not say which one sent it, so each call tries them in turn.
 */
object PushActions {
    private val ID = Regex("^[A-Za-z0-9_-]{1,32}$")
    private val NID = Regex("^[A-Za-z0-9_-]{1,64}$")

    /** The first profile for which [call] does not throw: true. All of them failing: false. Cancellation is never swallowed. */
    suspend fun firstSuccess(profileIds: List<String>, call: suspend (String) -> Unit): Boolean {
        for (id in profileIds) {
            try {
                call(id)
                return true
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // another profile's server answers 404 for a check-in that is not its own: no side effect, try the next
            }
        }
        return false
    }

    /** «Sì» / «Rimanda» from the lock screen: only a well-formed id and one of the server's three answers go out. */
    suspend fun answerCheckin(profiles: ProfileStore, repository: BrainRepository, id: String, answer: String): Boolean {
        if (!ID.matches(id) || answer !in CheckinPush.ANSWERS) return false
        return firstSuccess(profiles.state.value.profiles.map { it.id }) { repository.apiFor(it).answerCheckin(id, answer) }
    }

    /**
     * The delivery measure: these notifications reached this iPhone. [seen] is `nid@epochSeconds` (the notification's own date, so
     * the latency is the push's, not the time the app was next opened). Posting to every profile is harmless: the server filters by person.
     */
    suspend fun ack(profiles: ProfileStore, repository: BrainRepository, seen: List<String>) {
        val byTime = parseSeen(seen)
        if (byTime.isEmpty()) return
        for (p in profiles.state.value.profiles) {
            for ((at, ids) in byTime) {
                try {
                    repository.apiFor(p.id).ackNotifications(ids, PLATFORM, at)
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    // a lost ack is a lost data point, not an error
                }
            }
        }
    }

    /** `nid@epochSeconds` items grouped by time (one call each); a malformed item is dropped, a missing time means «now» (null). */
    fun parseSeen(seen: List<String>): Map<Double?, List<String>> {
        val out = linkedMapOf<Double?, MutableList<String>>()
        for (item in seen.take(100)) {
            val id = item.substringBefore('@')
            if (!NID.matches(id)) continue
            val at = item.substringAfter('@', "").toDoubleOrNull()?.takeIf { it > 0 }
            out.getOrPut(at) { mutableListOf() }.add(id)
        }
        return out
    }

    /** What the server still holds unread for the active profile: the ids (to take the read ones out of the lock screen) and the app's badge. */
    suspend fun unread(repository: BrainRepository, app: String): Reconcile? = try {
        val s = repository.sections()
        Reconcile(s.notifications(unread = true, limit = 100).results.map { it.id }, s.notificationsUnread(app))
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        null          // offline or signed out: leave the lock screen as it is
    }

    data class Reconcile(val unreadIds: List<String>, val badge: Int)

    const val PLATFORM = "ios"
}
