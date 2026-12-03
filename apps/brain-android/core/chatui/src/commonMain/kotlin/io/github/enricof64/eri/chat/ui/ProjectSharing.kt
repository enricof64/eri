// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.shared_error_generic
import io.github.enricof64.eri.chatui.resources.shared_error_no_group
import io.github.enricof64.eri.chatui.resources.shared_full
import io.github.enricof64.eri.chatui.shared.SharedInvitationCard
import io.github.enricof64.eri.chatui.shared.sharedErrorKey
import io.github.enricof64.eri.shared.history.FolderShares
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.InvitablePerson
import io.github.enricof64.eri.shared.history.SharedInvitation
import io.github.enricof64.eri.shared.history.SharedMember
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SharedFoldersApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * The host of shared chat folders (SPEC §805) for the project pages: whether the server offers them, the
 * invitations received, the members of the folders being looked at, and the answers (invite, role, remove,
 * accept, decline). The pieces it feeds are [io.github.enricof64.eri.chatui.shared.ShareMenuItem]'s entry in the
 * ⋮ menu, the «Shared with …» chip, the share sheet and the invitation cards of the projects list.
 */
class ProjectSharing(
    private val scope: CoroutineScope,
    private val api: suspend () -> SharedFoldersApi,
    /** `GET /v1/history` → `shared_folders`. */
    private val offered: suspend () -> Boolean,
    /** Called after an answer that changes the list of projects (accept). */
    var onChanged: () -> Unit = {},
) {
    var enabled by mutableStateOf(false); private set
    var invitations by mutableStateOf<List<SharedInvitation>>(emptyList()); private set
    var shares by mutableStateOf<Map<String, FolderShares>>(emptyMap()); private set
    /** The people the owner can invite, by folder; a folder missing here = not loaded yet. */
    var people by mutableStateOf<Map<String, List<InvitablePerson>>>(emptyMap()); private set
    /** Folders whose list of people could not be read (old server, network): the sheet falls back to typing a name. */
    var peopleFailed by mutableStateOf<Set<String>>(emptySet()); private set
    /** [sharedErrorKey] of the last failure; null = none. */
    var errorKey by mutableStateOf<String?>(null); private set
    private var started = false

    /** Reads whether sharing is offered and the invitations; once. */
    fun start() {
        if (started) return
        started = true
        scope.launch {
            enabled = try { offered() } catch (e: CancellationException) { throw e } catch (e: Exception) { false }
            if (enabled) refreshInvitations()
        }
    }

    fun refreshInvitations() = launchCall { invitations = it.invitations().results }

    /**
     * Reads the invitations once more and says whether one is still waiting for [folderId] (SPEC §832: a tap on an invitation
     * notification). False when it was answered or withdrawn, and when the server cannot be asked: never an error to show.
     */
    suspend fun pendingFor(folderId: String): Boolean = try {
        start()
        val list = api().invitations().results
        invitations = list
        list.any { it.folderId == folderId }
    } catch (e: CancellationException) { throw e } catch (e: Exception) { false }

    /** Reads the members of [p] (to know whether the person owns it and whom it is shared with). */
    fun load(p: HistoryProject) {
        if (!enabled) return
        launchCall { a -> shares = shares + (p.id to a.shares(p.id)) }
    }

    /** Reads the people to pick from for [p] (when its share sheet opens). A failure never blocks inviting. */
    fun loadPeople(p: HistoryProject) {
        if (!enabled) return
        scope.launch { readPeople(p.id) }
    }

    private suspend fun readPeople(id: String) {
        try {
            val list = api().candidates(id)
            people = people + (id to list); peopleFailed = peopleFailed - id
        } catch (e: CancellationException) { throw e } catch (e: Exception) {
            peopleFailed = peopleFailed + id
        }
    }

    fun clearError() { errorKey = null }
    fun invite(p: HistoryProject, userId: String, role: String) = change(p) { it.invite(p.id, userId, role) }
    fun setRole(p: HistoryProject, m: SharedMember, role: String) = change(p) { it.setRole(p.id, m.userId, role) }
    fun remove(p: HistoryProject, m: SharedMember) = change(p) { it.remove(p.id, m.userId) }
    /** The instructions of a work project (name, colour and folders stay the project's): owner and writers. */
    fun saveInstructions(p: HistoryProject, text: String) = launchCall { a -> a.setProjectInstructions(p.id, text); onChanged() }
    fun accept(i: SharedInvitation) = answer { it.accept(i.folderId) }
    fun decline(i: SharedInvitation) = answer { it.decline(i.folderId) }

    private fun change(p: HistoryProject, call: suspend (SharedFoldersApi) -> Unit) = launchCall { a ->
        call(a); shares = shares + (p.id to a.shares(p.id))
        if (p.id in people || p.id in peopleFailed) readPeople(p.id)       // the one just invited leaves the list
    }

    private fun answer(call: suspend (SharedFoldersApi) -> Unit) = launchCall { a ->
        call(a); invitations = a.invitations().results; onChanged()
    }

    private fun launchCall(block: suspend (SharedFoldersApi) -> Unit) {
        scope.launch {
            try { errorKey = null; block(api()) } catch (e: CancellationException) { throw e } catch (e: Exception) {
                errorKey = sharedErrorKey((e as? BrainApiException)?.code.orEmpty())
            }
        }
    }
}

/** The translated message of a [ProjectSharing.errorKey]. */
@Composable
fun sharedErrorText(key: String): String = stringResource(when (key) {
    "no_group" -> Res.string.shared_error_no_group
    "full" -> Res.string.shared_full
    else -> Res.string.shared_error_generic
})

/** The invitations received, as cards at the top of the projects list (nothing when there are none). */
@Composable
fun SharedInvitationsList(sharing: ProjectSharing?) {
    if (sharing == null) return
    LaunchedEffect(sharing) { sharing.start() }
    sharing.invitations.forEach { i ->
        SharedInvitationCard(i, onAccept = { sharing.accept(i) }, onDecline = { sharing.decline(i) })
    }
}
