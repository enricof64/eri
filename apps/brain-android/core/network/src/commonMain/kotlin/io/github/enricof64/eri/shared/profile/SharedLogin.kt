// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.profile

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// One login for the four iOS apps (SPEC 770). Each app has its own profile list (in its NSUserDefaults), so
// sharing the Keychain group is not enough on its own: an app that is logged in also leaves a «login offer»
// (server, name, token) in the shared group, and an app with no profile can take it with one tap.

/**
 * A [SecretStorage] that moves from [legacy] (where the tokens of the builds before the shared group live) to
 * [primary] (the group the four apps share). A login is NEVER lost to this class:
 *
 * - [get]: primary first; if it is empty OR fails, the legacy copy; that copy is then copied to primary and dropped
 *   from legacy only once the primary copy reads back (a failure anywhere leaves legacy untouched).
 * - [put]: primary; if it does not read back (no entitlement, unsigned build) the legacy store keeps it.
 * - [remove]: both, each on its own, so a logout cannot be undone by an old copy nor blocked by one failing store.
 */
class MigratingSecretStorage(
    private val primary: SecretStorage,
    private val legacy: SecretStorage,
) : SecretStorage {
    override fun get(key: String): String? {
        runCatching { primary.get(key) }.getOrNull()?.let { return it }
        val old = runCatching { legacy.get(key) }.getOrNull() ?: return null
        runCatching {
            primary.put(key, old)
            if (primary.get(key) == old) legacy.remove(key)
        }
        return old
    }

    override fun put(key: String, value: String) {
        val shared = runCatching { primary.put(key, value); primary.get(key) == value }.getOrDefault(false)
        if (shared) runCatching { legacy.remove(key) } else legacy.put(key, value)
    }

    override fun remove(key: String) {
        runCatching { primary.remove(key) }
        runCatching { legacy.remove(key) }
    }
}

/** Several stores that all hold the same secret (the places an old build may have put it): first hit wins, writes go to the first, removal hits all. */
class FirstOfSecretStorage(private val stores: List<SecretStorage>) : SecretStorage {
    override fun get(key: String): String? = stores.firstNotNullOfOrNull { runCatching { it.get(key) }.getOrNull() }
    override fun put(key: String, value: String) = stores.first().put(key, value)
    override fun remove(key: String) { stores.forEach { runCatching { it.remove(key) } } }
}

/** The Keychain access groups of the family, derived at runtime (the Apple team id is never written in the repo). */
object KeychainGroups {
    /** What follows the team prefix in the shared group: `<TEAM>.io.github.enricof64.eri.shared`. */
    const val SHARED_NAME = "io.github.enricof64.eri.shared"

    private val team = Regex("[A-Z0-9]{10}")

    /**
     * The team prefix from the access group an item without a group lands in (`<TEAM>.<bundle id>`, or
     * `<TEAM>.io.github.enricof64.eri.shared` when the entitlement lists the shared group first).
     * Null when it cannot be told (unsigned build, simulator): the caller then stays on its own group.
     */
    fun teamPrefix(defaultGroup: String?, bundleId: String?): String? {
        val g = defaultGroup ?: return null
        // Builds signed with the wildcard profile only (before the shared group) put items in `<TEAM>.*`.
        if (g.endsWith(".*") && team.matches(g.removeSuffix(".*"))) return g.removeSuffix(".*")
        for (suffix in listOfNotNull(bundleId, SHARED_NAME)) {
            if (g.endsWith(".$suffix")) {
                val prefix = g.removeSuffix(".$suffix")
                if (team.matches(prefix)) return prefix
            }
        }
        return null
    }

    fun shared(prefix: String) = "$prefix.$SHARED_NAME"
    fun own(prefix: String, bundleId: String) = "$prefix.$bundleId"

    /** The group of items saved by builds signed with the wildcard profile alone (no `keychain-access-groups` of their own). */
    fun wildcard(prefix: String) = "$prefix.*"
}

/** What an app that is logged in leaves for the others. The token is the same `sbmcp_` the app itself holds. */
@Serializable
data class SharedLoginOffer(
    val name: String,
    @SerialName("server_url") val serverUrl: String,
    val token: String,
    /** Which app left it: `brain`, `chat`, `notes`, `tasks`. */
    val from: String,
) {
    /** What the button says: the app that already has the login. */
    val fromLabel: String
        get() = when (from) {
            "brain" -> "ERI Brain"
            "chat" -> "ERI Chat"
            "notes" -> "ERI Note"
            "tasks" -> "ERI Task"
            else -> "ERI"
        }
}

class SharedLoginOffers(private val secrets: SecretStorage) {
    fun read(): SharedLoginOffer? = secrets.get(KEY)?.let {
        runCatching { BrainJson.decodeFromString(SharedLoginOffer.serializer(), it) }.getOrNull()
    }?.takeIf { it.token.isNotBlank() && it.serverUrl.isNotBlank() }

    fun publish(offer: SharedLoginOffer) {
        if (read() == offer) return
        secrets.put(KEY, BrainJson.encodeToString(SharedLoginOffer.serializer(), offer))
    }

    /** This app logged out: its own offer goes, another app's stays. */
    fun clearFrom(app: String) {
        if (read()?.from == app) secrets.remove(KEY)
    }

    private companion object { const val KEY = "shared.login.v1" }
}

/** Where the onboarding screen finds the offer; set once by the iOS apps (null elsewhere: nothing is offered). */
object SharedLoginHub {
    var offers: SharedLoginOffers? = null
}

/** Keeps the offer in step with the active profile of [app]: published at start and on every change, cleared on logout. */
class SharedLoginPublisher(
    private val profiles: ProfileStore,
    private val offers: SharedLoginOffers,
    private val app: String,
) {
    suspend fun sync() {
        val active = profiles.state.value.active
        val token = active?.let { profiles.token(it.id) }
        if (active == null || token == null) { offers.clearFrom(app); return }
        offers.publish(SharedLoginOffer(active.displayName ?: active.name, active.serverUrl, token, app))
    }

    fun start(scope: CoroutineScope) {
        scope.launch {
            profiles.state.map { it.activeId to it.tokenRevision }.distinctUntilChanged().collect { sync() }
        }
    }
}
