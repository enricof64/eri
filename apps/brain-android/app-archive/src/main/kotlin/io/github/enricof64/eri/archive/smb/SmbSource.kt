// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.smb

import io.github.enricof64.eri.archive.app.ArchiveEntry
import io.github.enricof64.eri.archive.app.ArchiveSource
import io.github.enricof64.eri.archive.app.BrowseProblem
import io.github.enricof64.eri.archive.app.BrowseRules
import io.github.enricof64.eri.archive.app.Listing

/** The flag that keeps SMB dark (docs/adr/0017-archive-smb-library.md). False in every build until slice A5 ships a screen for it. */
object SmbFeature {
    @Volatile var enabled: Boolean = false
}

/** The protocol dialects the app knows by name, oldest first. SMB1 is listed only so it can be refused by name. */
enum class SmbDialect { SMB1, SMB_2_0_2, SMB_2_1, SMB_3_0, SMB_3_0_2, SMB_3_1_1 }

/** What a connection needs. No password here: it lives in the Keystore and goes straight to the library. */
data class SmbPlace(
    val host: String,
    val share: String,
    val user: String,
    /** The oldest dialect the person (or the default) accepts. Never below SMB 2.0.2. */
    val minDialect: SmbDialect = SmbDialect.SMB_2_1,
    /** When true a server that cannot encrypt (SMB3) is refused, instead of working with signing alone. */
    val requireEncryption: Boolean = false,
)

enum class SmbConfigProblem { SMB1_REFUSED, BAD_HOST, BAD_SHARE, ADMIN_SHARE, NO_USER }

/** The rules of a place, checked before any connection is attempted. Pure. */
object SmbConfig {
    /** The first problem found, or null when the place may be used. */
    fun check(p: SmbPlace): SmbConfigProblem? = when {
        p.minDialect < SmbDialect.SMB_2_0_2 -> SmbConfigProblem.SMB1_REFUSED
        !hostOk(p.host) -> SmbConfigProblem.BAD_HOST
        p.share.endsWith("$") -> SmbConfigProblem.ADMIN_SHARE
        !shareOk(p.share) -> SmbConfigProblem.BAD_SHARE
        p.user.isBlank() || p.user.any { it.isISOControl() || it == '/' || it == '\\' } -> SmbConfigProblem.NO_USER
        else -> null
    }

    /** A bare host name or address: letters, digits, dot, dash, and colons for an IPv6 literal. No scheme, no port, no path. */
    private fun hostOk(h: String): Boolean =
        h.isNotEmpty() && h.length <= 253 && h.all { it.isLetterOrDigit() || it == '.' || it == '-' || it == ':' } && !h.startsWith(".") && !h.startsWith("-")

    private fun shareOk(s: String): Boolean =
        s.isNotEmpty() && s.length <= 80 && s.none { it.isISOControl() || it in "/\\:*?\"<>|" } && s != "." && s != ".."
}

/** What the transport says about one entry. */
data class SmbEntryInfo(val name: String, val isFolder: Boolean, val size: Long, /** Milliseconds since 1970, 0 when unknown. */ val modified: Long, val hiddenAttribute: Boolean)

/** Why a call failed, in terms of the library-neutral contract. The adapter maps its own exceptions to these. */
class SmbFailure(val kind: Kind, cause: Throwable? = null) : Exception(kind.name, cause) {
    enum class Kind { NOT_FOUND, NOT_A_FOLDER, DENIED, UNREACHABLE }
}

/** One connected share. The only thing `SmbSource` needs from a library; the smbj adapter (slice A5) implements it, tests use a fake. */
interface SmbShare {
    /** The children of [path] (relative to the share, `/` separators, "" is the root). Throws [SmbFailure]. */
    fun list(path: String): List<SmbEntryInfo>
}

/**
 * A share of a file server as an [ArchiveSource]: read-only, like the phone's A1 listing. Paths are plain names (no `..`, no empty
 * parts), the same rule as [LocalSource][io.github.enricof64.eri.archive.app.LocalSource]; the library is never given a path that
 * climbs out of the share.
 */
class SmbSource(private val share: SmbShare) : ArchiveSource {
    override fun list(path: String): Listing {
        if (!BrowseRules.isPlain(path)) return Listing.Failed(BrowseProblem.OUTSIDE)
        val infos = try {
            share.list(path)
        } catch (f: SmbFailure) {
            return Listing.Failed(
                when (f.kind) {
                    SmbFailure.Kind.NOT_FOUND -> BrowseProblem.NOT_FOUND
                    SmbFailure.Kind.NOT_A_FOLDER -> BrowseProblem.NOT_A_FOLDER
                    SmbFailure.Kind.DENIED -> BrowseProblem.DENIED
                    SmbFailure.Kind.UNREACHABLE -> BrowseProblem.UNREACHABLE
                },
            )
        }
        return Listing.Ok(
            infos.filter { it.name != "." && it.name != ".." && '/' !in it.name && '\\' !in it.name }.map { i ->
                ArchiveEntry(
                    name = i.name,
                    path = if (path.isEmpty()) i.name else "$path/${i.name}",
                    isFolder = i.isFolder,
                    size = if (i.isFolder) 0 else i.size,
                    modified = i.modified,
                    hidden = i.name.startsWith(".") || i.hiddenAttribute,
                )
            },
        )
    }
}
