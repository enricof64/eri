// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.spaces

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement

/**
 * A space the person belongs to (`GET /v1/app/spaces`, SPEC §49.2, §56).
 * `personal:<uid>` is today's experience; `ws_<ulid>` a work space.
 */
@Serializable
data class Space(
    val id: String,
    /** `personal` | `work`. */
    val kind: String = "personal",
    val name: String = "",
    /** `#rrggbb` or null: the tint of the header and the chip. */
    val color: String? = null,
    val icon: String? = null,
    val status: String = "active",
    /** The caller's role: `owner` | `admin` | `member` | `guest`. */
    val role: String? = null,
    /** `all` | `selected` (only some projects of the space). */
    @SerialName("project_scope") val projectScope: String? = null,
    /** Selected-scope members: the invited project ids. */
    val projects: List<String> = emptyList(),
    val slug: String? = null,
    val instructions: String? = null,
    /** Work spaces: whether the server administrator may read it (§3.3), shown in «Membri». */
    @SerialName("admin_read_all") val adminReadAll: Boolean? = null,
    /** The space's memory scope (members only, additive). */
    @SerialName("scope_id") val scopeId: String? = null,
) {
    val isWork: Boolean get() = kind == "work" || SpaceRules.isWorkId(id)
    val canManage: Boolean get() = role == "owner" || role == "admin"
}

@Serializable
data class SpaceList(
    val spaces: List<Space> = emptyList(),
    @SerialName("default_space") val defaultSpace: String? = null,
    /** `SPACES_ENABLED` on the server: off = only the personal space, no switcher. */
    val enabled: Boolean = false,
)

@Serializable
data class SpaceCreate(val name: String? = null, val color: String? = null)

@Serializable
data class SpacePatch(val name: String? = null, val color: String? = null, val instructions: String? = null)

@Serializable
data class SpaceMember(
    @SerialName("user_id") val userId: String,
    @SerialName("display_name") val displayName: String? = null,
    val role: String = "member",
    @SerialName("project_scope") val projectScope: String = "all",
    /** Full view only (owners/admins): project id → project role. */
    val projects: Map<String, String> = emptyMap(),
    /** ERI Code in this space (owners/admins by role, members with the flag, SPEC §55.1). */
    val code: Boolean? = null,
)

@Serializable
data class SpaceMemberList(
    val members: List<SpaceMember> = emptyList(),
    @SerialName("admin_read_all") val adminReadAll: Boolean? = null,
)

/** `POST …/members`: an existing account; `projects` only with `selected`. */
@Serializable
data class SpaceMemberBody(
    @SerialName("user_id") val userId: String,
    val role: String = "member",
    @SerialName("project_scope") val projectScope: String = "all",
    val projects: List<String>? = null,
    val code: Boolean? = null,
)

@Serializable
data class SpaceMemberPatch(
    val role: String? = null,
    @SerialName("project_scope") val projectScope: String? = null,
    val projects: List<String>? = null,
    val code: Boolean? = null,
)

@Serializable
data class SpaceCandidate(@SerialName("user_id") val userId: String, @SerialName("display_name") val displayName: String? = null)

@Serializable
data class SpaceCandidates(val people: List<SpaceCandidate> = emptyList())

/** A first-class project of a space (SPEC §51). */
@Serializable
data class SpaceProject(
    val id: String,
    val name: String = "",
    val slug: String? = null,
    val key: String? = null,
    val description: String? = null,
    val status: String = "active",
    @SerialName("has_repo") val hasRepo: Boolean = false,
    val links: List<JsonElement> = emptyList(),
    /** Derived by the server from [links] (see [io.github.enricof64.eri.shared.history.ProjectCapabilities]); null = old server. */
    val capabilities: io.github.enricof64.eri.shared.history.ProjectCapabilities? = null,
)

@Serializable
data class SpaceProjectList(val projects: List<SpaceProject> = emptyList())

@Serializable
data class SpaceProjectCreate(val name: String)

@Serializable
data class AdminSpacesSetting(
    @SerialName("admin_read_all") val adminReadAll: Boolean = false,
    val source: String? = null,
    val enabled: Boolean = false,
)

@Serializable
data class AdminSpacesPatch(@SerialName("admin_read_all") val adminReadAll: Boolean)
