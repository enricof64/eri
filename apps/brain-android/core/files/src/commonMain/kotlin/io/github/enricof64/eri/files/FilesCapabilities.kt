// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/** What a backend can do. The UI is driven by this set: it hides what the backend cannot do, it never shows a dead button. */
enum class Capability {
    BROWSE, READ, THUMBNAILS, PREVIEW,
    /** Create, replace, rename, move, trash. */
    WRITE,
    /** Open/append/commit uploads that survive a dropped connection (the server keeps the offset). */
    RESUMABLE_UPLOAD,
    /** `GET /ops/{op_id}`: ask whether a request was applied. Without it an unknown outcome cannot be resolved. */
    OP_LOOKUP,
    NAME_SEARCH,
    /** Search by meaning and an answer card (a Brain call, not a files-server route). */
    SEMANTIC_SEARCH,
    /** Share a space with other accounts (per space, not per folder). */
    SHARE_WITH_PEOPLE,
    EXTERNAL_LINKS,
    /** A journal and op lookup good enough for a two-way synced folder (spec 994). */
    TWO_WAY_SYNC,
    VERSIONS, TRASH,
    /** Delete a trash entry for good, or empty the trash. The server has no such route yet (the nightly purge only): never in [Capabilities.NATIVE]. */
    TRASH_PURGE,
    /** Share ONE folder with people (`/items/{uid}/members`). Not constant: the server has it only when its switch is on, so a backend learns it with a probe. */
    SHARE_FOLDER,
    /** Offers of a space or folder with an accept/decline answer, and the person's own devices (`/v1/files/invitations`, `/devices`). Learned with a probe: a server older than schema v8 has neither. */
    INVITATIONS,
    /** Links inside a project folder, and favourites (`/links`, `/favourites`, SPEC 1011). Learned with a probe: the server has them only when its switch is on. */
    FOLDER_LINKS,
    /** Advisory locks (`locked_by`). */
    LOCKS,
    /** Document metadata of the pipeline: type, correspondent, deadlines. */
    DOCUMENT_METADATA,
    /** Edit office documents in an editor (WOPI host): `capabilities.edit_office` of `GET /v1/files/spaces`. Learned, never assumed: the server has it only when its switch is on. */
    EDIT_OFFICE,
}

/** Numbers a backend states about itself (the native server's are the ones in the code). */
data class Limits(
    val maxPageSize: Int = 2000,
    val maxOpsPerBatch: Int = 200,
    val maxSearchResults: Int = 200,
    val thumbnailSizes: List<Int> = listOf(128, 256, 512),
)

data class Capabilities(val supported: Set<Capability>, val limits: Limits = Limits()) {
    operator fun contains(c: Capability): Boolean = c in supported
    fun has(vararg c: Capability): Boolean = c.all { it in supported }

    companion object {
        val NONE = Capabilities(emptySet())

        /**
         * The ERI Files server (spec 991-994, and the routes of `api.rs`, `browse.rs`, `share.rs`). Constant, not negotiated:
         * there is no capabilities route (GAPS). SEMANTIC_SEARCH and EXTERNAL_LINKS are NOT here: the first is a Brain call
         * that a composed backend adds, the second needs its own spec.
         */
        val NATIVE = Capabilities(
            setOf(
                Capability.BROWSE, Capability.READ, Capability.THUMBNAILS, Capability.PREVIEW, Capability.WRITE,
                Capability.RESUMABLE_UPLOAD, Capability.OP_LOOKUP, Capability.NAME_SEARCH, Capability.SHARE_WITH_PEOPLE,
                Capability.TWO_WAY_SYNC, Capability.VERSIONS, Capability.TRASH, Capability.LOCKS, Capability.DOCUMENT_METADATA,
            ),
        )
    }
}

/** What a person may try, in UI terms. */
enum class FilesAction(val needs: Set<Capability>, val role: SpaceRole) {
    OPEN(setOf(Capability.BROWSE, Capability.READ), SpaceRole.READ),
    BROWSE_FOLDER(setOf(Capability.BROWSE), SpaceRole.READ),
    SHOW_THUMBNAIL(setOf(Capability.THUMBNAILS), SpaceRole.READ),
    PREVIEW(setOf(Capability.PREVIEW), SpaceRole.READ),
    SEARCH_NAME(setOf(Capability.NAME_SEARCH), SpaceRole.READ),
    ASK(setOf(Capability.SEMANTIC_SEARCH), SpaceRole.READ),
    /** Keep a copy on the phone: purely client side, needs only READ. */
    PIN_OFFLINE(setOf(Capability.READ), SpaceRole.READ),
    UPLOAD(setOf(Capability.WRITE), SpaceRole.WRITE),
    CREATE_FOLDER(setOf(Capability.WRITE), SpaceRole.WRITE),
    RENAME(setOf(Capability.WRITE), SpaceRole.WRITE),
    MOVE(setOf(Capability.WRITE), SpaceRole.WRITE),
    TRASH_ITEM(setOf(Capability.WRITE, Capability.TRASH), SpaceRole.WRITE),
    VIEW_TRASH(setOf(Capability.TRASH), SpaceRole.READ),
    RESTORE_TRASH(setOf(Capability.TRASH, Capability.WRITE), SpaceRole.WRITE),
    /** Delete one trash entry for good. */
    PURGE_TRASH_ITEM(setOf(Capability.TRASH, Capability.TRASH_PURGE), SpaceRole.WRITE),
    /** Delete everything in the trash: the owner only. */
    EMPTY_TRASH(setOf(Capability.TRASH, Capability.TRASH_PURGE), SpaceRole.OWNER),
    /** The folders other people shared with me (`GET /v1/files/shared`): any role, as long as the server has the route. */
    VIEW_SHARED_FOLDERS(setOf(Capability.SHARE_FOLDER), SpaceRole.READ),
    /** The inbox of offers and the person's devices: any role, as long as the server has the routes. */
    VIEW_INVITATIONS(setOf(Capability.INVITATIONS), SpaceRole.READ),
    /** Who can see ONE folder: the server lets the owner of the space manage it, nobody else. */
    SHARE_FOLDER(setOf(Capability.SHARE_FOLDER), SpaceRole.OWNER),
    /** The links of a project folder, and the favourites of the person. */
    VIEW_LINKS(setOf(Capability.FOLDER_LINKS), SpaceRole.READ),
    /** Add or remove a link in a project folder (write on the space), or a favourite (any role: it is the person's own). */
    ADD_LINK(setOf(Capability.FOLDER_LINKS, Capability.WRITE), SpaceRole.WRITE),
    FAVOURITE(setOf(Capability.FOLDER_LINKS), SpaceRole.READ),
    VIEW_VERSIONS(setOf(Capability.VERSIONS), SpaceRole.READ),
    RESTORE_VERSION(setOf(Capability.VERSIONS, Capability.WRITE), SpaceRole.WRITE),
    /** Who has access: the server shows it to the owner only. */
    SEE_MEMBERS(setOf(Capability.SHARE_WITH_PEOPLE), SpaceRole.OWNER),
    SHARE_WITH_PEOPLE(setOf(Capability.SHARE_WITH_PEOPLE), SpaceRole.OWNER),
    CREATE_EXTERNAL_LINK(setOf(Capability.EXTERNAL_LINKS), SpaceRole.OWNER),
    SYNC_FOLDER(setOf(Capability.TWO_WAY_SYNC, Capability.OP_LOOKUP, Capability.WRITE), SpaceRole.WRITE),
    SHOW_LOCK(setOf(Capability.LOCKS), SpaceRole.READ),
    /** Open an office document in the editor, read only ("View"). */
    VIEW_OFFICE(setOf(Capability.EDIT_OFFICE, Capability.READ), SpaceRole.READ),
    /** Open it to change it ("Edit"), and make a blank document: needs write on the space. */
    EDIT_OFFICE(setOf(Capability.EDIT_OFFICE, Capability.READ, Capability.WRITE), SpaceRole.WRITE),
    NEW_OFFICE(setOf(Capability.EDIT_OFFICE, Capability.WRITE), SpaceRole.WRITE),
}

/** The single gate: an action is offered when the backend has what it needs AND the role in this space is high enough. */
object FilesGate {
    fun allowed(action: FilesAction, caps: Capabilities, role: SpaceRole): Boolean =
        caps.supported.containsAll(action.needs) && role >= action.role

    fun allowedActions(caps: Capabilities, role: SpaceRole): Set<FilesAction> =
        FilesAction.entries.filter { allowed(it, caps, role) }.toSet()

    /** The role the server states for a space: `role` wins; the booleans are the fallback of an older server. */
    fun roleOf(space: Space): SpaceRole = when {
        space.manage -> SpaceRole.OWNER
        space.writable -> SpaceRole.WRITE
        else -> SpaceRole.READ
    }
}
