// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * One offer of a space or a folder (`GET /v1/files/invitations`, docs/dev/eri-files-identity-and-invites.md). An offer gives no access:
 * the person accepts it (or not) and only then does the server write the grant.
 */
@Serializable
data class Invitation(
    val id: Long,
    /** `space` or `folder`. */
    val kind: String = "space",
    val space: String,
    /** The folder's id; null for a whole space. */
    val item: String? = null,
    /** What is offered: the space's or the folder's name. */
    val name: String,
    val role: String = "read",
    /** `pending`, `accepted`, `declined`, `revoked`, `expired`. */
    val status: String = "pending",
    val created: Long = 0,
    val expires: Long = 0,
    /** Who offered it (in `received`). */
    val from: String = "",
    /** Who it is offered to (in `sent`). */
    val member: String = "",
) {
    val isFolder: Boolean get() = kind == "folder"
    val spaceRole: SpaceRole get() = SpaceRole.parse(role)
}

@Serializable
data class InvitationsResponse(val received: List<Invitation> = emptyList(), val sent: List<Invitation> = emptyList())

/** A credential of one of the person's devices (never the token): `GET /v1/files/devices`. */
@Serializable
data class DeviceInfo(
    val id: Long,
    val name: String,
    val scope: String = "",
    val owner: String = "",
    val readonly: Boolean = false,
    val created: Long = 0,
    @SerialName("last_used") val lastUsed: Long? = null,
    val revoked: Boolean = false,
)

@Serializable
data class DevicesResponse(val devices: List<DeviceInfo> = emptyList())

/** The invitations inbox: what waits for the person's answer, what they offered, and the two answers. State only; the screen draws it. */
class InvitationsController(private val backend: FilesBackend) {
    data class Ui(
        val loading: Boolean = true,
        val received: List<Invitation> = emptyList(),
        val sent: List<Invitation> = emptyList(),
        /** The ids being answered right now (a double tap sends once). */
        val busy: Set<Long> = emptySet(),
        val error: FilesError? = null,
        /** The last answer that went through, for a line of feedback. */
        val answered: Invitation? = null,
        val accepted: Boolean = false,
    )

    private val _state = MutableStateFlow(Ui())
    val state: StateFlow<Ui> = _state.asStateFlow()

    private companion object {
        val NEWEST_FIRST = compareByDescending<Invitation> { it.created }.thenByDescending { it.id }
    }

    /** How many offers wait: the number on the badge. */
    val waiting: Int get() = _state.value.received.count { it.status == "pending" }

    suspend fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        try {
            val r = backend.invitations()
            _state.update { it.copy(loading = false, received = r.received.sortedWith(NEWEST_FIRST), sent = r.sent.sortedWith(NEWEST_FIRST)) }
        } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            _state.update { it.copy(loading = false, error = e) }
        }
    }

    suspend fun accept(id: Long) = answer(id, true)
    suspend fun decline(id: Long) = answer(id, false)

    private suspend fun answer(id: Long, accept: Boolean) {
        val inv = _state.value.received.firstOrNull { it.id == id } ?: return
        if (id in _state.value.busy) return
        _state.update { it.copy(busy = it.busy + id, error = null) }
        try {
            backend.answerInvitation(id, accept)
            _state.update { it.copy(busy = it.busy - id, received = it.received.filterNot { r -> r.id == id }, answered = inv, accepted = accept) }
        } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            // a 404 says it is already answered, withdrawn or expired: the line goes, with no scary message
            val gone = e is FilesError.NotFound
            _state.update { it.copy(busy = it.busy - id, error = if (gone) null else e, received = if (gone) it.received.filterNot { r -> r.id == id } else it.received) }
        }
    }

    suspend fun withdraw(id: Long) {
        try {
            backend.withdrawInvitation(id)
        } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            if (e !is FilesError.NotFound) { _state.update { it.copy(error = e) }; return }
        }
        refresh()
    }
}

/** "My devices": list and revoke. The server shows a person only their own. */
class DevicesController(private val backend: FilesBackend) {
    data class Ui(val loading: Boolean = true, val devices: List<DeviceInfo> = emptyList(), val error: FilesError? = null)

    private val _state = MutableStateFlow(Ui())
    val state: StateFlow<Ui> = _state.asStateFlow()

    suspend fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        try {
            val d = backend.devices()
            // a revoked device is history: the person looks for what still works
            _state.update { Ui(false, d.filterNot { x -> x.revoked }.sortedBy { x -> x.id }) }
        } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            _state.update { it.copy(loading = false, error = e) }
        }
    }

    suspend fun revoke(id: Long) {
        try {
            backend.revokeDevice(id)
        } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            if (e !is FilesError.NotFound) { _state.update { it.copy(error = e) }; return }
        }
        refresh()
    }
}
