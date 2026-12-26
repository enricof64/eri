// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * Unicode normalisation, injected: commonMain has no `java.text` and the platforms differ (Android `java.text.Normalizer`,
 * iOS `precomposedStringWithCanonicalMapping`). The platform implementations arrive in S1; until then [NoNormalizer] is the
 * default and the server's 409 `name_exists` stays the authority.
 */
interface NameNormalizer {
    /** NFC of [s]. */
    fun nfc(s: String): String

    /** Lower-case as Rust's `str::to_lowercase` does (NOT a full case fold: `ß` stays `ß`). */
    fun lower(s: String): String = s.lowercase()
}

/** Normalises nothing: composed and decomposed spellings are NOT seen as equal. Only for tests and until S1. */
object NoNormalizer : NameNormalizer {
    override fun nfc(s: String): String = s
}

/**
 * The name rules of the server, copied from `valid_name`, `is_hidden_name` and `name_key`
 * (`rust/crates/eri-files-core/src/{model,names}.rs`). A name is NEVER rewritten: these functions only say whether a name is
 * acceptable and whether two names collide in one folder.
 */
object FilesNames {
    const val MAX_NAME_BYTES = 255
    const val ROOT_SENTINEL = ".eri-root"
    const val STAGING_SUFFIX = ".eri-part"

    /** Why a name cannot be used. */
    enum class Problem { EMPTY, DOT, TOO_LONG, SEPARATOR, NUL, HIDDEN }

    /** `valid_name` (non-empty, not `.` or `..`, at most 255 UTF-8 BYTES, no `/` and no NUL) plus the two names the tree never shows. */
    fun problem(name: String): Problem? = when {
        name.isEmpty() -> Problem.EMPTY
        name == "." || name == ".." -> Problem.DOT
        name.contains('/') -> Problem.SEPARATOR
        name.contains('\u0000') -> Problem.NUL
        name.encodeToByteArray().size > MAX_NAME_BYTES -> Problem.TOO_LONG
        isHidden(name) -> Problem.HIDDEN
        else -> null
    }

    fun isValid(name: String): Boolean = problem(name) == null

    /** Names the server never lists (`is_hidden_name`): the sync sentinel and the staging suffix. */
    fun isHidden(name: String): Boolean = name == ROOT_SENTINEL || name.endsWith(STAGING_SUFFIX)

    /** `name_key`: `lowercase(NFC(name))`. Unique per folder. */
    fun nameKey(name: String, n: NameNormalizer): String = n.lower(n.nfc(name))

    /** Two names that cannot live in one folder. */
    fun collide(a: String, b: String, n: NameNormalizer): Boolean = nameKey(a, n) == nameKey(b, n)

    /** A name that is probably NOT in NFC (it carries a combining mark): with [NoNormalizer] this is the only warning available. */
    fun maybeDecomposed(name: String): Boolean = name.any { it.code in 0x0300..0x036F || it.code in 0x1AB0..0x1AFF || it.code in 0x1DC0..0x1DFF || it.code in 0x20D0..0x20FF }

    /**
     * The names of [existing] that [candidate] would collide with (same key, different spelling or equal). The upload queue and
     * rename use it BEFORE sending: `A.txt` over `a.txt` is a 409, not an overwrite.
     */
    fun collisions(candidate: String, existing: Collection<String>, n: NameNormalizer): List<String> {
        val k = nameKey(candidate, n)
        return existing.filter { nameKey(it, n) == k }
    }

    /**
     * [name] when nothing in [taken] collides with it, else `base (2).ext`, `base (3).ext`... The share sheet uses it: a file sent from
     * another app must not be refused for a name the person never chose. A person's own pick in a folder still goes through the
     * refusal of the queue. The result is valid (the base is cut so the name stays within the byte limit).
     */
    fun uniqueName(name: String, taken: Collection<String>, n: NameNormalizer): String {
        if (collisions(name, taken, n).isEmpty()) return name
        val dot = name.lastIndexOf('.')
        val (base, ext) = if (dot > 0) name.substring(0, dot) to name.substring(dot) else name to ""
        var i = 2
        while (true) {
            val suffix = " ($i)$ext"
            var b = base
            while ((b + suffix).encodeToByteArray().size > MAX_NAME_BYTES && b.length > 1) b = b.dropLast(1)
            val candidate = b + suffix
            if (collisions(candidate, taken, n).isEmpty()) return candidate
            i++
        }
    }
}

/** Paths of a space: slash-separated, no leading slash, as the ops take them. Tree items have no path: carry it while browsing. */
object FilePath {
    fun split(path: String): List<String> = path.split('/').filter { it.isNotEmpty() }
    fun join(parts: List<String>): String = parts.joinToString("/")
    fun child(folder: String, name: String): String = if (folder.isEmpty()) name else "${folder.trimEnd('/')}/$name"
    fun parent(path: String): String = split(path).dropLast(1).joinToString("/")
    fun name(path: String): String = split(path).lastOrNull().orEmpty()

    /** Every component is a valid name and there is at least one. */
    fun problem(path: String): FilesNames.Problem? {
        val parts = split(path)
        if (parts.isEmpty()) return FilesNames.Problem.EMPTY
        return parts.firstNotNullOfOrNull { FilesNames.problem(it) }
    }

    /** True when [path] is [folder] or below it (folder moves: a folder cannot go into itself). */
    fun isInside(path: String, folder: String): Boolean {
        val p = split(path)
        val f = split(folder)
        return p.size >= f.size && p.take(f.size) == f
    }
}
