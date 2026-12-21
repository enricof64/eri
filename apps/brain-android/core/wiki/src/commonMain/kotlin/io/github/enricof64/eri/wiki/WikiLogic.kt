// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.wiki

import io.ktor.http.decodeURLPart

/**
 * The pure part of the native wiki (SPEC §806), a port of `eri-brain-dashboard/js/wiki/model.js`: grouping of wikis, tree
 * flattening, wikilink resolution, link suggestions, search chips and error mapping. No UI, no network, no clock, so
 * `commonTest` covers it.
 */
object WikiLogic {
    /** A page id is a 26-character ULID (Crockford base32). */
    val PAGE_ID_RE = Regex("^[0-9A-HJKMNP-TV-Z]{26}$")
    val PROJECT_ID_RE = Regex("^pr_[0-9A-HJKMNP-TV-Z]{26}$")

    fun isPageId(s: String?): Boolean = s != null && PAGE_ID_RE.matches(s)
    fun isProjectId(s: String?): Boolean = s != null && PROJECT_ID_RE.matches(s)

    /** `brain://wiki/<page id>` → the id, else null (the id is validated, a link is never an authorisation). */
    fun pageIdFromLink(link: String): String? {
        val m = LINK_RE.matchEntire(link.trim()) ?: return null
        return m.groupValues[1].takeIf { isPageId(it) }
    }

    fun pageLink(id: String): String? = id.takeIf { isPageId(it) }?.let { "brain://wiki/$it" }

    private val LINK_RE = Regex("^brain://wiki/([^/?#]+)(?:[?#].*)?$", RegexOption.IGNORE_CASE)

    /** The languages offered for a code block (the readers highlight them; empty = plain text). Same list as `CODE_LANGS` in js/wiki/view.js. */
    val CODE_LANGS = listOf("", "javascript", "typescript", "python", "bash", "json", "yaml", "sql", "html", "css", "go", "rust", "kotlin", "swift", "java", "cpp", "markdown")

    // ── images ───────────────────────────────────────────────────────────────
    /**
     * The path inside the wiki's `_assets/` folder that a page-relative image address points at, decoded
     * (`../../_assets/siyuan/a%201.jpeg` from `chap/sec/_index.md` is `siyuan/a 1.jpeg`), or null when the address is absolute, a URL,
     * climbs out of the wiki, or lands anywhere but `_assets/`. Port of `assetPath` in `js/wiki/model.js`; both are driven by one case table.
     */
    fun assetPath(pagePath: String, url: String): String? {
        val u = url.trim()
        if (SCHEME_OR_ROOT.containsMatchIn(u)) return null
        val parts = pagePath.split('/').dropLast(1).toMutableList()
        for (seg in u.substringBefore('?').substringBefore('#').split('/')) {
            when (seg) {
                ".." -> { if (parts.isEmpty()) return null; parts.removeAt(parts.lastIndex) }
                "", "." -> Unit
                else -> parts.add(runCatching { seg.decodeURLPart() }.getOrDefault(seg))
            }
        }
        return if (parts.size >= 2 && parts[0] == "_assets") parts.drop(1).joinToString("/") else null
    }

    private val SCHEME_OR_ROOT = Regex("^([a-zA-Z][a-zA-Z0-9+.-]*:|/)")

    // ── wikis: sidebar groups ────────────────────────────────────────────────
    sealed interface Group {
        val wikis: List<WikiInfo>
        data class Server(override val wikis: List<WikiInfo>) : Group
        data class Home(override val wikis: List<WikiInfo>) : Group
        /** One group per work project; [title] is the project's name when known, else the first wiki's title. */
        data class Project(val projectKey: String, val projectId: String?, val title: String, override val wikis: List<WikiInfo>) : Group
        data class Other(override val wikis: List<WikiInfo>) : Group
        /** Reference wikis (a vehicle manual, an imported handbook): last, muted, read-only by nature. */
        data class Reference(override val wikis: List<WikiInfo>) : Group
    }

    fun isReference(w: WikiInfo?) = w != null && w.kind == "reference"

    private fun isWork(w: WikiInfo) = !isReference(w) && (w.kind == "work-project" || w.space.startsWith("ws_"))

    /** Server, Home, then one group per work project, then the rest (same order as the web sidebar). */
    fun groupWikis(wikis: List<WikiInfo>, projectNames: Map<String, String> = emptyMap()): List<Group> {
        val out = ArrayList<Group>()
        wikis.filter { it.kind == "server" }.takeIf { it.isNotEmpty() }?.let { out += Group.Server(it) }
        wikis.filter { it.kind == "home" }.takeIf { it.isNotEmpty() }?.let { out += Group.Home(it) }
        val work = wikis.filter(::isWork)
        val seen = HashSet<String>()
        for (w in work) {
            val key = w.projectId ?: w.space
            if (!seen.add(key)) continue
            out += Group.Project(key, w.projectId, projectNames[w.projectId] ?: w.title,
                work.filter { (it.projectId ?: it.space) == key })
        }
        wikis.filter { it.kind !in listOf("server", "home", "work-project", "reference") && !it.space.startsWith("ws_") }
            .takeIf { it.isNotEmpty() }?.let { out += Group.Other(it) }
        wikis.filter(::isReference).takeIf { it.isNotEmpty() }?.let { out += Group.Reference(it) }
        return out
    }

    // ── tree ─────────────────────────────────────────────────────────────────
    /** A visible row of the tree. */
    data class TreeRow(val node: TreeNode, val depth: Int, val open: Boolean, val hasKids: Boolean) {
        val key: String get() = node.key
    }

    /** Depth-first visible rows; children show only when their folder key is in [open]. */
    fun flattenTree(tree: List<TreeNode>, open: Set<String>): List<TreeRow> {
        val out = ArrayList<TreeRow>()
        fun walk(nodes: List<TreeNode>, depth: Int) {
            for (n in nodes) {
                val isOpen = n.key in open
                out += TreeRow(n, depth, isOpen, n.children.isNotEmpty())
                if (isOpen && n.children.isNotEmpty()) walk(n.children, depth + 1)
            }
        }
        walk(tree, 0)
        return out
    }

    /** The nodes from the root down to page [id] (empty when absent). */
    fun trail(tree: List<TreeNode>, id: String): List<TreeNode> {
        fun walk(nodes: List<TreeNode>, acc: List<TreeNode>): List<TreeNode>? {
            for (n in nodes) {
                val t = acc + n
                if (n.id == id) return t
                walk(n.children, t)?.let { return it }
            }
            return null
        }
        return walk(tree, emptyList()) ?: emptyList()
    }

    /** Titles from the root down to [id]. */
    fun breadcrumbs(tree: List<TreeNode>, id: String): List<String> = trail(tree, id).map { it.title }

    /** The keys of every node above page [id], so the tree opens itself on a deep link. */
    fun ancestorKeys(tree: List<TreeNode>, id: String): Set<String> =
        trail(tree, id).dropLast(1).map { it.key }.toSet()

    /** A page that comes from the SiYuan import is a read-only mirror: it is edited in SiYuan, never here. */
    fun isSiyuanSource(page: WikiPage, wiki: WikiInfo?): Boolean {
        fun prop(k: String) = (page.props[k] as? kotlinx.serialization.json.JsonPrimitive)?.content?.lowercase()
        return prop("source") == "siyuan" || prop("import_kind") == "siyuan" || wiki?.kind == "siyuan"
    }

    /** The nodes under page [id] (empty when it is a leaf or absent). */
    fun childrenOf(tree: List<TreeNode>, id: String): List<TreeNode> = trail(tree, id).lastOrNull()?.children.orEmpty()

    /** The page above [id] in the tree (skipping bare folders), or null at the top. */
    fun parentPage(tree: List<TreeNode>, id: String): TreeNode? = trail(tree, id).dropLast(1).lastOrNull { it.id != null }

    /** The pages before and after [id] among the pages of the same parent. */
    fun siblingsOf(tree: List<TreeNode>, id: String): io.github.enricof64.eri.shared.text.Neighbours<TreeNode> {
        val t = trail(tree, id)
        if (t.isEmpty()) return io.github.enricof64.eri.shared.text.Neighbours(null, null)
        val level = if (t.size == 1) tree else t[t.size - 2].children
        return io.github.enricof64.eri.shared.text.neighboursOf(level.filter { it.id != null }) { it.id == id }
    }

    /** Rows of the children block of a page: a bare folder opens in place (when its key is in [open]), a page opens as a page. */
    fun childRows(children: List<TreeNode>, open: Set<String>): List<TreeRow> {
        val out = ArrayList<TreeRow>()
        for (n in children) {
            val isOpen = n.id == null && n.key in open
            out += TreeRow(n, 0, isOpen, n.id == null && n.children.isNotEmpty())
            if (isOpen) n.children.forEach { out += TreeRow(it, 1, false, false) }
        }
        return out
    }

    /** Every page of the tree in reading order (folders without a page are skipped), for suggestions. */
    fun pagesOf(tree: List<TreeNode>): List<TreeNode> {
        val out = ArrayList<TreeNode>()
        fun walk(nodes: List<TreeNode>) { for (n in nodes) { if (n.id != null) out += n; walk(n.children) } }
        walk(tree)
        return out
    }

    // ── wikilinks ────────────────────────────────────────────────────────────
    /** Sentinel hosts of the links [linkify] writes: `.invalid` never resolves, and the reader intercepts them. */
    const val LINK_OPEN = "https://wiki.invalid/p/"
    const val LINK_NEW = "https://wiki.invalid/new/"

    /** `https://wiki.invalid/p/<id>` → the page id; null for anything else. */
    fun targetOfHref(href: String): HrefTarget? = when {
        href.startsWith(LINK_OPEN) -> href.removePrefix(LINK_OPEN).takeIf { isPageId(it) }?.let { HrefTarget.Page(it) }
        href.startsWith(LINK_NEW) -> HrefTarget.NewPage(percentDecode(href.removePrefix(LINK_NEW)))
        else -> null
    }

    sealed interface HrefTarget {
        data class Page(val id: String) : HrefTarget
        data class NewPage(val title: String) : HrefTarget
    }

    private val WIKILINK = Regex("""(!?)\[\[([^\[\]\n|#]+?)(?:#([^\[\]\n|]*))?(?:\|([^\[\]\n]*))?\]\]""")
    private val FENCE = Regex("""^\s{0,3}(```+|~~~+)""")

    /**
     * The body with `[[wikilinks]]` turned into Markdown links the reader understands: a resolved link →
     * `[label](https://wiki.invalid/p/<id>)`, an unresolved one → `[label](https://wiki.invalid/new/<title>)` (a tap offers
     * to create it). Code blocks and inline code are left alone; an embed `![[x]]` that was not expanded stays its name in italics (the
     * reader passes the server's `/render` body, where embeds are already expanded). [outgoing] is what `GET /page/{id}/outgoing` returned.
     */
    fun linkify(body: String, outgoing: List<OutgoingLink>): String {
        val ids = HashMap<String, String>()
        for (l in outgoing) l.id?.let { ids[l.targetText.trim().lowercase()] = it }
        var fence = ""
        return body.split("\n").joinToString("\n") { line ->
            val f = FENCE.find(line)
            if (f != null) {
                val c = f.groupValues[1].substring(0, 1)
                fence = if (fence.isEmpty()) c else if (fence == c) "" else fence
                return@joinToString line
            }
            if (fence.isNotEmpty() || !line.contains("[[")) return@joinToString line
            // inline code (`like this`) is left alone, the text between the spans is linkified
            val sb = StringBuilder()
            var last = 0
            for (m in INLINE_CODE.findAll(line)) {
                sb.append(linkifyText(line.substring(last, m.range.first), ids)).append(m.value)
                last = m.range.last + 1
            }
            sb.append(linkifyText(line.substring(last), ids))
            sb.toString()
        }
    }

    private val INLINE_CODE = Regex("`[^`]*`")

    private fun linkifyText(part: String, ids: Map<String, String>): String = WIKILINK.replace(part) { m ->
        val (bang, target, _, label) = m.destructured
        val name = target.trim()
        if (bang.isNotEmpty()) return@replace "_${label.ifBlank { name }.trim()}_"
        val shown = label.ifBlank { name }.trim()
        val id = ids[name.lowercase()]
        if (id != null) "[$shown]($LINK_OPEN$id)" else "[$shown]($LINK_NEW${percentEncode(name)})"
    }

    // ── search ───────────────────────────────────────────────────────────────
    data class QueryChip(val op: String, val value: String, val negated: Boolean)

    val OPERATORS = listOf("tag:", "path:", "file:", "type:", "status:", "prop:")

    private val CHIP = Regex("""(?:^|\s)(-?)(tag|path|file|type|status|prop):("[^"]*"|\S+)""")

    /** The operators of a search box, only to show them as chips (the server parses the real query). */
    fun queryChips(q: String): List<QueryChip> = CHIP.findAll(q).map {
        QueryChip(it.groupValues[2], it.groupValues[3].removeSurrounding("\""), it.groupValues[1].isNotEmpty())
    }.toList()

    data class Suggestion(val id: String, val title: String, val via: String, val rank: Int)

    /** Link suggestions while typing `[[…`: titles and aliases that contain [fragment], prefix matches first. */
    fun suggestLinks(pages: List<WikiPage>, fragment: String, limit: Int = 8): List<Suggestion> {
        val f = fragment.lowercase().trim()
        if (f.isEmpty()) return emptyList()
        return pages.mapNotNull { p ->
            val names = listOf(p.title) + p.aliases
            val at = names.indexOfFirst { it.lowercase().contains(f) }
            if (at < 0) null
            else Suggestion(p.id, p.title, if (at == 0) "" else names[at], if (names[at].lowercase().startsWith(f)) 0 else 1)
        }.sortedWith(compareBy<Suggestion> { it.rank }.thenBy { it.title.lowercase() }).take(limit)
    }

    // ── the open `[[` before the caret (editor) ──────────────────────────────
    /** The text typed after an unclosed `[[` that ends at [caret], or null. */
    fun openWikilinkFragment(text: String, caret: Int): String? {
        val upto = text.substring(0, caret.coerceIn(0, text.length))
        val at = upto.lastIndexOf("[[")
        if (at < 0) return null
        val frag = upto.substring(at + 2)
        return if (frag.contains(']') || frag.contains('\n')) null else frag
    }

    /** [text] with the unclosed `[[fragment` before [caret] completed to `[[title]]`; returns the new text and caret. */
    fun completeWikilink(text: String, caret: Int, title: String): Pair<String, Int> {
        val c = caret.coerceIn(0, text.length)
        val at = text.substring(0, c).lastIndexOf("[[")
        if (at < 0) return text to c
        val insert = "[[$title]]"
        return (text.substring(0, at) + insert + text.substring(c)) to (at + insert.length)
    }


    // ── creating ─────────────────────────────────────────────────────────────
    /** The kinds the «New wiki» form offers (the web asks for the same five); work wikis come from a work space. */
    val WIKI_KINDS = listOf("custom", "product", "reference", "home", "server")

    /** Where new pages may be added: the server says writable; a reference wiki and a SiYuan source are kept as they are. */
    fun canCreateIn(w: WikiInfo?): Boolean = w != null && w.writable && w.kind != "reference" && w.kind != "siyuan"

    /** A title as the server keeps it: spaces collapsed, trimmed, at most [max] characters. */
    fun cleanTitle(t: String, max: Int = 200): String = t.replace(Regex("\\s+"), " ").trim().take(max).trim()

    private val FOLD = mapOf(
        'à' to "a", 'á' to "a", 'â' to "a", 'ã' to "a", 'ä' to "a", 'å' to "a", 'æ' to "ae", 'ç' to "c",
        'è' to "e", 'é' to "e", 'ê' to "e", 'ë' to "e", 'ì' to "i", 'í' to "i", 'î' to "i", 'ï' to "i", 'ñ' to "n",
        'ò' to "o", 'ó' to "o", 'ô' to "o", 'õ' to "o", 'ö' to "o", 'ø' to "o", 'œ' to "oe",
        'ù' to "u", 'ú' to "u", 'û' to "u", 'ü' to "u", 'ý' to "y", 'ÿ' to "y", 'ß' to "ss",
    )

    /** The slug a wiki title suggests (the server wants a-z, 0-9 and «-», at most 48): accents folded, never empty. */
    fun slugify(title: String): String {
        val folded = buildString { for (ch in title.lowercase()) append(FOLD[ch] ?: ch.toString()) }
        val s = folded.replace(Regex("[^a-z0-9]+"), "-").trim('-').take(40).trim('-')
        return s.ifEmpty { "wiki" }
    }

    /** [base], or `base-2`, `base-3`... until it is not in [taken] (the slugs already in that space). */
    fun uniqueSlug(base: String, taken: Set<String>): String {
        if (base !in taken) return base
        var n = 2
        while ("$base-$n" in taken) n++
        return "$base-$n"
    }

    /** What kind of space [id] is: «personal», «shared» (the family or another shared scope) or «work». */
    fun spaceKind(id: String): String = when {
        id.startsWith("personal:") -> "personal"
        id.startsWith("shared:") -> "shared"
        id.startsWith("ws_") -> "work"
        else -> "other"
    }

    /** The name after the colon of a shared space (`shared:family` → `family`). */
    fun spaceName(id: String): String = id.substringAfter(':', id)

    /**
     * Is there already a page called [title] under [parentKey] (a page id or a folder path; null = the top of the wiki)?
     * The server accepts it (the file gets a «-2» name), so this only warns.
     */
    fun titleTaken(tree: List<TreeNode>, parentKey: String?, title: String): Boolean {
        val t = cleanTitle(title).lowercase()
        if (t.isEmpty()) return false
        fun find(nodes: List<TreeNode>): TreeNode? {
            for (n in nodes) { if (n.key == parentKey) return n; find(n.children)?.let { return it } }
            return null
        }
        val siblings = if (parentKey == null) tree else find(tree)?.children.orEmpty()
        return siblings.any { it.id != null && it.title.trim().lowercase() == t }
    }

    // ── errors ───────────────────────────────────────────────────────────────
    /** The kinds of failure the screens explain; each maps to a catalogue string in the UI layer. */
    enum class WikiError { Disabled, NotFound, Forbidden, Stale, Conflict, Secret, TooLarge, Exists, BadAsset, Offline, Unauthorized, Other }

    /** A `wiki.*` code (or a transport status) → the kind of failure; unknown codes are [WikiError.Other] (show the server's message). */
    fun errorKind(code: String, status: Int = 0): WikiError = when (code) {
        "wiki.disabled" -> WikiError.Disabled
        "wiki.not_found" -> WikiError.NotFound
        "wiki.forbidden" -> WikiError.Forbidden
        "wiki.stale" -> WikiError.Stale
        "wiki.conflict" -> WikiError.Conflict
        "wiki.secret" -> WikiError.Secret
        "wiki.too_large" -> WikiError.TooLarge
        "wiki.exists" -> WikiError.Exists
        "wiki.bad_asset" -> WikiError.BadAsset
        "network" -> WikiError.Offline
        else -> when {
            status == 0 && code == "no_profile" -> WikiError.Offline
            status == 401 -> WikiError.Unauthorized
            else -> WikiError.Other
        }
    }

    /** What an edit conflict means for the editor: the person's text is kept, the server's is shown. */
    data class Stale(val keep: String, val server: String, val rev: Long, val same: Boolean)

    fun resolveStale(localBody: String, server: WikiPage): Stale =
        Stale(localBody, server.body, server.rev, localBody.trim() == server.body.trim())

    // ── small helpers ────────────────────────────────────────────────────────
    private const val HEX = "0123456789ABCDEF"

    internal fun percentEncode(s: String): String = buildString {
        for (b in s.encodeToByteArray()) {
            val c = b.toInt() and 0xff
            val ch = c.toChar()
            if (c < 0x80 && (ch.isLetterOrDigit() || ch in "-._~")) append(ch)
            else { append('%'); append(HEX[c shr 4]); append(HEX[c and 0x0f]) }
        }
    }

    internal fun percentDecode(s: String): String {
        if ('%' !in s) return s
        val out = ArrayList<Byte>(s.length)
        var i = 0
        while (i < s.length) {
            val c = s[i]
            if (c == '%' && i + 2 < s.length) {
                val hi = s[i + 1].digitToIntOrNull(16)
                val lo = s[i + 2].digitToIntOrNull(16)
                if (hi != null && lo != null) { out.add(((hi shl 4) or lo).toByte()); i += 3; continue }
            }
            c.toString().encodeToByteArray().forEach { out.add(it) }
            i++
        }
        return out.toByteArray().decodeToString()
    }
}
