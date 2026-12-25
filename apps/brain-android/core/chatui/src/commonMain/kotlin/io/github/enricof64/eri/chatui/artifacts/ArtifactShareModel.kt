// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.shared.history.ArtifactShareConfig
import io.github.enricof64.eri.shared.history.ArtifactShareLink
import io.github.enricof64.eri.shared.history.ArtifactShareMade
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What went wrong with a share, as something the sheet has a localised text for (the server's `share.<code>`). */
enum class ShareError {
    SCAN_UNAVAILABLE, UNSCANNED, BLOCKED, QUOTA, TOO_LARGE, DISABLED, NOT_ALLOWED, NOT_CONFIGURED, DAYS, PASSWORD,
    EPHEMERAL, NOT_SHAREABLE, NO_SPACE, NO_PERSONAL_SPACE, NAME_TAKEN, UNREACHABLE, EMPTY, DOWNLOADS, GENERIC;

    companion object {
        fun fromCode(code: String?): ShareError {
            val c = code ?: return GENERIC
            return if (c.startsWith("share.")) byName(c.removePrefix("share.")) else GENERIC
        }

        private fun byName(name: String): ShareError = when (name) {
            "scan_unavailable" -> SCAN_UNAVAILABLE
            "unscanned" -> UNSCANNED
            "blocked" -> BLOCKED
            "quota" -> QUOTA
            "too_large" -> TOO_LARGE
            "disabled" -> DISABLED
            "not_allowed" -> NOT_ALLOWED
            "not_configured" -> NOT_CONFIGURED
            "days" -> DAYS
            "password" -> PASSWORD
            "ephemeral" -> EPHEMERAL
            "not_shareable" -> NOT_SHAREABLE
            "no_space" -> NO_SPACE
            "no_space_of_yours" -> NO_PERSONAL_SPACE
            "name_taken" -> NAME_TAKEN
            "files_unreachable" -> UNREACHABLE
            "empty" -> EMPTY
            else -> GENERIC
        }
    }
}

/** What a person typed that cannot be sent, before anything is. */
enum class ShareProblem { DAYS, PASSWORD, DOWNLOADS }

/** Why the action is greyed out for someone who could share (nothing is shown to someone who may not). */
enum class ShareHint { LINKS_OFF, NOT_CONFIGURED }

object ArtifactShareRules {
    /** A card or a map cannot be shared; everything else when the server says the person may. */
    val NOT_SHAREABLE = setOf("ui", "map")
    const val MAX_DOWNLOADS = 100_000

    fun offered(cfg: ArtifactShareConfig?, type: String): Boolean = cfg?.enabled == true && type !in NOT_SHAREABLE

    fun hint(cfg: ArtifactShareConfig?): ShareHint? = if (cfg == null || cfg.enabled) null else when (cfg.reason) {
        "links_off" -> ShareHint.LINKS_OFF
        "not_configured" -> ShareHint.NOT_CONFIGURED
        else -> null
    }

    /** Whole days left (rounded up), 0 when over. */
    fun daysLeft(expires: Double, now: Double): Int = if (expires <= now) 0 else kotlin.math.ceil((expires - now) / 86400.0).toInt()

    fun problem(cfg: ArtifactShareConfig?, days: Int, ownPassword: Boolean, password: String, maxDownloads: Int?): ShareProblem? {
        val top = minOf(90, cfg?.maxDays ?: 90)
        if (days < 1 || days > top) return ShareProblem.DAYS
        if (ownPassword && password.length < (cfg?.passwordMin ?: 12)) return ShareProblem.PASSWORD
        if (maxDownloads != null && (maxDownloads < 1 || maxDownloads > MAX_DOWNLOADS)) return ShareProblem.DOWNLOADS
        return null
    }
}

data class ArtifactShareState(
    val config: ArtifactShareConfig? = null,
    val open: Boolean = false,
    val busy: Boolean = false,
    val links: List<ArtifactShareLink> = emptyList(),
    /** The link just made, with the password it was made with: held in memory until the sheet closes, never saved. */
    val made: ArtifactShareMade? = null,
    val error: ShareError? = null,
)

/** The state behind the «Share with a link» sheet of the artifact viewer. */
class ArtifactShareModel(private val scope: CoroutineScope, private val source: ArtifactSource) {
    private val _state = MutableStateFlow(ArtifactShareState())
    val state: StateFlow<ArtifactShareState> = _state.asStateFlow()
    private var artifact: String? = null

    /** Asks the server once whether the action is offered (a failure leaves it hidden: nothing to say about it). */
    fun loadConfig() {
        if (_state.value.config != null) return
        scope.launch { runCatching { source.shareConfig() }.getOrNull()?.let { c -> _state.update { it.copy(config = c) } } }
    }

    fun open(artifactId: String) {
        artifact = artifactId
        _state.update { it.copy(open = true, made = null, error = null, links = emptyList(), busy = false) }
        scope.launch { refreshLinks(artifactId) }
    }

    fun close() = _state.update { it.copy(open = false, made = null, error = null, busy = false) }

    private suspend fun refreshLinks(id: String) {
        val links = try { source.shareLinks(id) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
        if (artifact == id) _state.update { it.copy(links = links) }
    }

    fun create(version: Int?, days: Int, ownPassword: Boolean, password: String, maxDownloads: Int?) {
        val id = artifact ?: return
        val cfg = _state.value.config
        ArtifactShareRules.problem(cfg, days, ownPassword, password, maxDownloads)?.let { p ->
            _state.update { it.copy(error = when (p) {
                ShareProblem.PASSWORD -> ShareError.PASSWORD
                ShareProblem.DOWNLOADS -> ShareError.DOWNLOADS
                ShareProblem.DAYS -> ShareError.DAYS
            }) }
            return
        }
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, error = null) }
        scope.launch {
            try {
                val made = source.createShare(id, version, days, password.takeIf { ownPassword }, maxDownloads)
                _state.update { it.copy(made = made, busy = false) }
                refreshLinks(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, error = ShareError.fromCode((e as? BrainApiException)?.code)) }
            }
        }
    }

    fun revoke(shareId: String) {
        val id = artifact ?: return
        scope.launch {
            try {
                source.revokeShare(id, shareId)
                refreshLinks(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(error = ShareError.fromCode((e as? BrainApiException)?.code)) }
            }
        }
    }
}
