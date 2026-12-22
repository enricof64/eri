// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException

/**
 * Sharing ONE folder with people: what the owner's sheet does. People are scopes (spaces' members are scopes too), written in
 * lowercase. The roles of a folder are read and write: the server has no folder admin and only the owner of the space manages
 * grants. A grant that is not higher than one the member already has from above changes nothing: the sheet says so before it sends.
 */
class FolderSharingController(
    private val backend: FilesBackend,
    private val space: String,
    private val folderId: String,
) {
    sealed interface Sheet {
        data class Ready(val members: FolderMembers) : Sheet
        data class Failed(val error: FilesError) : Sheet
    }

    sealed interface Outcome {
        data object Done : Outcome
        /** The server has offers: the person was INVITED and gets access when they accept. */
        data object Offered : Outcome
        /** Nothing sent: the member already has this much from above. */
        data class NoEffect(val already: SpaceRole) : Outcome
        data class Invalid(val why: Why) : Outcome
        data class Failed(val error: FilesError) : Outcome
    }

    enum class Why { EMPTY, TOO_LONG, BAD_CHARS, ROLE }

    suspend fun load(): Sheet = try { Sheet.Ready(backend.folderMembers(space, folderId)) } catch (e: CancellationException) { throw e } catch (e: FilesError) { Sheet.Failed(e) }

    /** [current] is the sheet on screen (for the inherited roles). */
    suspend fun grant(current: FolderMembers, member: String, role: SpaceRole): Outcome {
        val m = member.trim().lowercase()
        problem(m)?.let { return Outcome.Invalid(it) }
        if (role != SpaceRole.READ && role != SpaceRole.WRITE) return Outcome.Invalid(Why.ROLE)
        val direct = current.members.firstOrNull { it.member == m }?.spaceRole
        val above = current.inheritedRole(m)
        // a new grant that does not raise what the member has from above is a no-op on the server's rule (the maximum wins)
        if (direct == null && above != null && above >= role) return Outcome.NoEffect(above)
        // a server with offers never grants straight away: the other person answers first
        if (Capability.INVITATIONS in backend.capabilities) return call(Outcome.Offered) { backend.offerShare(space, m, role, folderId) }
        return call { backend.setFolderMember(space, folderId, m, role) }
    }

    suspend fun revoke(member: String): Outcome = call { backend.removeFolderMember(space, folderId, member) }

    private suspend fun call(ok: Outcome = Outcome.Done, f: suspend () -> Unit): Outcome = try { f(); ok } catch (e: CancellationException) { throw e } catch (e: FilesError) { Outcome.Failed(e) }

    companion object {
        fun problem(member: String): Why? = when {
            member.isEmpty() -> Why.EMPTY
            member.length > 64 -> Why.TOO_LONG
            !member.all { it.isLetterOrDigit() || it == '-' || it == '_' || it == '.' || it == ':' } -> Why.BAD_CHARS
            else -> null
        }
    }
}
