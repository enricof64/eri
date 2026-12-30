// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * An in-memory [FilesBackend] with INVENTED data (Alice, Bob, Carla) that follows the server's rules where the app depends on
 * them: unique names per folder by `lowercase(NFC(name))`, content and place revisions, `If-Match`-style bases, `expected_item`,
 * trash, versions, resumable uploads with offsets, stored operation results and a failure injector. It is the default source of
 * the demo screens and of every test of the layers above.
 */
class FakeBackend(
    override val capabilities: Capabilities = Capabilities.NATIVE,
    private val names: NameNormalizer = NoNormalizer,
    private val clockSec: () -> Long = { 1_800_000_000L },
    /**
     * Adds a space of Carla's that the caller sees ONLY through two shared folders (no root to list, `shared_roots` set), the way the
     * server will treat a person with folder grants only. Off by default so the other tests keep their three spaces.
     */
    folderOnlyDemo: Boolean = false,
) : FilesBackend {
    private class Node(
        val id: String, var name: String, val isDir: Boolean, var parent: Node?, var bytes: ByteArray = ByteArray(0),
        var contentRev: Long = 1, var placeRev: Long = 1, var dirRev: Long = 0, var mtime: Long = 0,
    ) {
        val children = ArrayList<Node>()
        var deleted = false
    }

    private class SpaceState(val info: Space, val root: Node) {
        val trash = ArrayList<Triple<Long, String, Node>>()
        val versions = HashMap<String, ArrayList<FileVersion>>()
        val journal = ArrayList<Change>()
        val members = LinkedHashMap<String, SpaceRole>()
        /** folder id -> member -> role (the grants of ONE folder) */
        val folderMembers = HashMap<String, LinkedHashMap<String, SpaceRole>>()
        val opResults = HashMap<String, OpRecord>()
        val opFingerprints = HashMap<String, String>()
        var epoch = 1L
    }

    private class Upload(val request: UploadRequest, var data: ByteArray = ByteArray(0))

    private val spaces = LinkedHashMap<String, SpaceState>()
    private val uploads = HashMap<String, Upload>()
    private var seq = 0L
    private var idCounter = 0L
    private var trashCounter = 0L
    private var uploadCounter = 0L

    /** Failures to raise, in order, one per call of any method. */
    val failures = ArrayDeque<FilesError>()
    /** When true the NEXT commit is applied and then answered with [FilesError.Unreachable]: the lost answer of spec 994. */
    var loseNextCommitAnswer = false
    /** When true a commit never answers (a request cut by the system): lets a test cancel a drain in the middle of one. */
    var hangOnCommit = false
    /** Plays a server that refuses the `hash` field of an upload (one that predates it). */
    var rejectHash = false
    /** Where the stored operation results begin: results with a `ts` at or before it count as expired. */
    var opFloorSec = 0L
    var callLog = ArrayList<String>()

    /** space -> (folder id -> role) of the folders shared with the caller; a space listed here has no root for the caller. */
    private val sharedRoots = LinkedHashMap<String, LinkedHashMap<String, SpaceRole>>()

    init {
        seed()
        if (folderOnlyDemo) {
            addSpace("carla-docs", "carla", SpaceRole.READ, null)
            put("carla-docs", "Trip/plan.md", "# Trip\n- train at 8".encodeToByteArray())
            put("carla-docs", "Trip/Photos/readme.txt", "photos of the trip".encodeToByteArray())
            put("carla-docs", "Private/diary.txt", "not for you".encodeToByteArray())
            put("carla-docs", "Budget/2026.csv", "month,amount\njan,10".encodeToByteArray())
            shareWithCaller("carla-docs", "Trip", SpaceRole.READ)
            shareWithCaller("carla-docs", "Budget", SpaceRole.WRITE)
        }
    }

    /** Test and demo setup: [path] of [space] is shared with the caller as [role], and the caller loses the root of that space. */
    fun shareWithCaller(space: String, path: String, role: SpaceRole) {
        val st = spaceOf(space)
        val f = find(st.root, FilePath.split(path))?.takeIf { it.isDir } ?: throw IllegalArgumentException("no such folder: $path")
        sharedRoots.getOrPut(space) { LinkedHashMap() }[f.id] = role
    }

    /** Is [n] inside a folder shared with the caller (or one itself)? */
    private fun inShared(space: String, st: SpaceState, n: Node): Boolean {
        val roots = sharedRoots[space] ?: return true
        var a: Node? = n
        while (a != null) { if (a.id in roots) return true; a = a.parent }
        return false
    }

    override suspend fun sharedWithMe(): List<SharedFolder> {
        call("sharedWithMe")
        return sharedRoots.flatMap { (space, m) ->
            val st = spaceOf(space)
            m.mapNotNull { (id, role) -> findById(st.root, id)?.let { SharedFolder(space, it.id, it.name, role.wire, st.info.scope) } }
        }
    }
    // ---- public links (EXTERNAL_LINKS): the server's rules, in memory ----
    private class LinkState(var link: ShareLink, val spaceName: String, var password: String)
    private val links = ArrayList<LinkState>()
    private var linkCounter = 0
    /** The attachment gate is down: creating a link fails 503 `scan_unavailable` (the server's default, `ERI_FILES_SHARE_SCAN=1`). */
    var scanDown = false
    /** The installation has the scan switched off (`ERI_FILES_SHARE_SCAN=0`): new links are made, marked `unscanned`. */
    var scanOff = false
    /** A file the scanner cannot take (by name, too big for it). By default the link is made and marked `unscanned` (the server's
     *  `ERI_FILES_SHARE_SCAN_OVER_LIMIT=allow_unscanned`); with [overLimitBlocks] it fails 422 `unscanned`. */
    var unscannableName: String? = null
    /** `ERI_FILES_SHARE_SCAN_OVER_LIMIT=block`. */
    var overLimitBlocks = false
    /** A file the gate refuses (by name): creating a link with it fails 422 `blocked`. */
    var infectedName: String? = null
    /** Spaces of which the caller sees only one folder: creating there is 404 (the route "does not exist" for them). */
    val folderOnlySpaces = HashSet<String>()
    /** The total life of a link, creation plus extensions (the server's `ERI_FILES_SHARE_MAX_LIFE_DAYS`). */
    var shareLifeCapDays = 90
    /** `GET /v1/share-links/config` exists; false is an older server (404): clients then use their built-in range. */
    var shareConfigRoute = true
    /** The caller is the administrator of the server: only then does `settings` answer (403 otherwise). */
    var shareAdmin = false
    /** What runs now (the administrator's settings over the environment); creation and extension obey [ShareSettingValues.maxDays]. */
    var shareSettingsNow = ShareSettingValues()
    /** The caller's own limits as `config` reports them. */
    var shareCallerLimits = ShareLimits()
    private val shareEnvironment = ShareSettingValues()

    init { seedLinks() }


    private fun newId(): String { idCounter++; return "0190c0de-0000-7000-8000-" + idCounter.toString().padStart(12, '0') }

    private fun spaceOf(name: String): SpaceState = spaces[name] ?: throw FilesError.NotFound("no such space")

    private fun call(what: String) { callLog.add(what); failures.removeFirstOrNull()?.let { throw it } }

    private fun addSpace(name: String, scope: String, role: SpaceRole, quota: Long?, kind: String = "personal") {
        val root = Node(newId(), "", true, null)
        val info = Space(name, kind, scope, role >= SpaceRole.WRITE, role == SpaceRole.OWNER, role.wire, quota, 0, 0, 1, 0, root.id)
        spaces[name] = SpaceState(info, root)
    }

    private fun seed() {
        addSpace("alice", "alice", SpaceRole.OWNER, 10_000_000)
        addSpace("family", "family", SpaceRole.WRITE, null)
        addSpace("bob-shared", "bob", SpaceRole.READ, null)
        spaces["alice"]!!.members["bob"] = SpaceRole.READ
        spaces["alice"]!!.members["carla"] = SpaceRole.WRITE
        put("alice", "Taxes/2026/declaration.pdf", "pdf bytes alice".encodeToByteArray())
        put("alice", "Taxes/2026/receipt-garage.png", "png bytes".encodeToByteArray())
        put("alice", "Notes/shopping.md", "# Shopping\n- bread\n".encodeToByteArray())
        put("alice", "Notes/Café menu.txt", "croissant".encodeToByteArray())
        put("family", "Holidays/itinerary.md", "Day 1: arrive".encodeToByteArray())
        put("family", "Insurance/policy-home.pdf", "policy bytes".encodeToByteArray())
        put("bob-shared", "Garden/plan.md", "tomatoes".encodeToByteArray())
    }

    private fun seedLinks() {
        val now = clockSec()
        fun add(title: String, space: String, createdAgoDays: Int, leftDays: Int, state: String, scan: String, downloads: Long, last: Long?, failed: Long) {
            linkCounter++
            val id = "demoLink" + linkCounter.toString().padStart(14, '0')
            links.add(LinkState(ShareLink(id, "files", title, state, now - createdAgoDays * ShareRules.DAY_SEC, now + leftDays * ShareRules.DAY_SEC, 2_048_000, 3, null, "download", scan, space, downloads, last, failed), space, "Demo-Pass-" + linkCounter))
        }
        add("Tax papers 2026", "alice", 2, 5, "active", "clean", 3, now - 3600, 0)
        add("Holiday photos", "alice", 1, 6, "active", "unscanned", 0, null, 2)
        add("Old contract", "alice", 9, -2, "expired", "clean", 1, now - 5 * ShareRules.DAY_SEC, 0)
        add("Wrong file", "family", 4, 3, "revoked", "clean", 0, null, 0)
    }

    private fun find(root: Node, parts: List<String>): Node? {
        var n: Node = root
        for (p in parts) n = n.children.firstOrNull { !it.deleted && FilesNames.collide(it.name, p, names) } ?: return null
        return n
    }

    private fun mkdirs(st: SpaceState, parts: List<String>): Node {
        var n = st.root
        for (p in parts) {
            val c = n.children.firstOrNull { !it.deleted && FilesNames.collide(it.name, p, names) }
            n = c ?: Node(newId(), p, true, n).also { n.children.add(it); touch(st, it, "create") }
        }
        return n
    }

    /** Adds an invented file (a host's demo that needs real bytes, e.g. a PDF a viewer can open). Creates the folders. */
    fun addFile(space: String, path: String, bytes: ByteArray) = put(space, path, bytes)

    private fun put(space: String, path: String, bytes: ByteArray) {
        val st = spaces[space]!!
        val parts = FilePath.split(path)
        val dir = mkdirs(st, parts.dropLast(1))
        val node = Node(newId(), parts.last(), false, dir, bytes)
        dir.children.add(node); touch(st, node, "create")
    }

    private fun touch(st: SpaceState, n: Node, op: String) {
        seq++
        n.mtime = clockSec()
        var a: Node? = n.parent
        while (a != null) { a.dirRev = seq; a = a.parent }
        st.journal.add(Change(seq, op, n.id, n.isDir, n.parent?.id, n.name, n.contentRev, n.placeRev, n.bytes.size.toLong(), hashOf(n), clockSec(), "fake"))
    }

    private fun hashOf(n: Node): String? = if (n.isDir) null else "b3" + n.bytes.fold(7L) { h, b -> h * 31 + b }.toULong().toString(16).padStart(14, '0')
    private fun etagOf(n: Node) = if (n.isDir) "d${n.dirRev}" else "${n.contentRev}-${hashOf(n)!!.take(16)}"

    private fun json(n: Node, st: SpaceState, path: String? = null, detail: Boolean = false) = FileItem(
        id = n.id, name = n.name, isDir = n.isDir, size = if (n.isDir) 0 else n.bytes.size.toLong(), mtime = n.mtime,
        contentRev = n.contentRev, placeRev = n.placeRev, etag = etagOf(n), hash = hashOf(n), parent = n.parent?.id,
        dirRev = if (n.isDir) n.dirRev else null, path = path, space = if (path != null) st.info.name else null,
        versions = if (detail) st.versions[n.id]?.size ?: 0 else null,
    )

    private fun pathOf(n: Node): String { val p = ArrayList<String>(); var a: Node? = n; while (a?.parent != null) { p.add(0, a.name); a = a.parent }; return p.joinToString("/") }

    private fun requireWrite(st: SpaceState) { if (!st.info.writable) throw FilesError.Forbidden("read-only space") }

    // ---- browse ----
    override suspend fun spaces(): List<Space> {
        call("spaces")
        return spaces.values.map { s ->
            val roots = sharedRoots[s.info.name]
            // a person with folder grants only learns nothing about the space as a whole: no root, no size, no head
            if (roots != null) s.info.copy(root = null, sharedRoots = roots.keys.toList(), role = SpaceRole.READ.wire, writable = false, manage = false)
            else s.info.copy(usedBytes = used(s.root), head = seq, epoch = s.epoch)
        }
    }
    private fun used(n: Node): Long = if (n.isDir) n.children.filter { !it.deleted }.sumOf { used(it) } else n.bytes.size.toLong()

    override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage {
        call("listFolder")
        val st = spaceOf(space)
        val dir = if (parent == null) st.root.takeIf { sharedRoots[space] == null } ?: throw FilesError.NotFound("no such folder")
            else findById(st.root, parent)?.takeIf { it.isDir && inShared(space, st, it) } ?: throw FilesError.NotFound("no such folder")
        val sorted = dir.children.filter { !it.deleted }.sortedBy { it.name.lowercase() }
        val rest = if (after == null) sorted else sorted.dropWhile { it.name.lowercase() <= after.lowercase() }
        val page = rest.take(limit)
        val next = if (rest.size > limit) page.last().name else null
        return FolderPage(dir.id, "d${dir.dirRev}", page.map { json(it, st).copy(parent = dir.id) }, next)
    }

    private fun findById(n: Node, id: String): Node? {
        if (n.id == id && !n.deleted) return n
        for (c in n.children) if (!c.deleted) findById(c, id)?.let { return it }
        return null
    }

    override suspend fun item(space: String, id: String): FileItem {
        call("item"); val st = spaceOf(space)
        val n = findById(st.root, id)?.takeIf { inShared(space, st, it) } ?: throw FilesError.NotFound("no such item")
        return json(n, st, pathOf(n), detail = true)
    }

    override suspend fun readContent(space: String, id: String, offset: Long, length: Long?): ByteArray {
        call("readContent")
        val n = findById(spaceOf(space).root, id)?.takeIf { !it.isDir } ?: throw FilesError.NotFound("no such file")
        val end = if (length == null) n.bytes.size else minOf(n.bytes.size.toLong(), offset + length).toInt()
        return n.bytes.copyOfRange(offset.toInt().coerceAtMost(n.bytes.size), end)
    }

    override suspend fun thumbnail(space: String, id: String, size: Int): ByteArray {
        call("thumbnail")
        val n = findById(spaceOf(space).root, id) ?: throw FilesError.NotFound()
        if (!n.name.lowercase().let { it.endsWith(".png") || it.endsWith(".jpg") }) throw FilesError.Unsupported("no preview for this file")
        return "thumb:$size".encodeToByteArray()
    }

    override suspend fun preview(space: String, id: String): Preview {
        call("preview")
        val n = findById(spaceOf(space).root, id)?.takeIf { !it.isDir } ?: throw FilesError.NotFound()
        val l = n.name.lowercase()
        return when {
            l.endsWith(".pdf") -> throw FilesError.ClientRender()
            l.endsWith(".md") || l.endsWith(".txt") -> Preview("text", false, n.bytes)
            else -> throw FilesError.Unsupported("no preview for this file")
        }
    }

    override suspend fun searchNames(query: String, space: String?, limit: Int): List<FileItem> {
        call("searchNames")
        val q = query.trim().lowercase()
        val out = ArrayList<FileItem>()
        for (st in spaces.values) {
            if (space != null && st.info.name != space) continue
            fun walk(n: Node) { for (c in n.children) if (!c.deleted) { if (c.name.lowercase().contains(q)) out.add(json(c, st, pathOf(c))); walk(c) } }
            walk(st.root)
        }
        return out.sortedBy { !it.name.lowercase().startsWith(q) }.take(limit)
    }

    /** The demo answer: only names that match the words, with an invented passage. A real one is a Brain call (GAPS). */
    override suspend fun ask(query: String, space: String?): SemanticAnswer {
        call("ask")
        val hits = searchNames(query.split(' ').maxByOrNull { it.length } ?: query, space, 5)
        return if (hits.isEmpty()) SemanticAnswer("", emptyList())
        else SemanticAnswer("Found ${hits.size} file(s) that match.", hits.map { AnswerSource(it.space.orEmpty(), it.id, it.path.orEmpty(), "invented passage") }, hits)
    }

    // ---- write ----
    override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> {
        call("apply"); val st = spaceOf(space); requireWrite(st)
        return ops.map { op ->
            val fp = op.withOpId("").toString()
            val seen = st.opFingerprints[op.opId]
            when {
                seen != null && seen != fp -> OpOutcome.Failed(FilesError.OpIdReused())
                else -> st.opResults[op.opId]?.let { r -> findById(st.root, r.item.orEmpty())?.let { OpOutcome.Done(json(it, st)) } } ?: runOp(st, op).also { if (it is OpOutcome.Done) st.opFingerprints[op.opId] = fp }
            }
        }
    }

    private fun runOp(st: SpaceState, op: FileOp): OpOutcome = try {
        val item = when (op) {
            is FileOp.Mkdir -> {
                val parts = FilePath.split(op.path); checkPath(op.path)
                val parent = find(st.root, parts.dropLast(1))?.takeIf { it.isDir } ?: throw FilesError.ParentMissing()
                if (parent.children.any { !it.deleted && FilesNames.collide(it.name, parts.last(), names) }) throw FilesError.NameExists()
                Node(newId(), parts.last(), true, parent).also { parent.children.add(it); touch(st, it, "create") }
            }
            is FileOp.Move -> {
                checkPath(op.from); checkPath(op.to)
                val n = find(st.root, FilePath.split(op.from)) ?: throw FilesError.NotFound()
                checkBase(st, n, op.expectedItem, op.baseContentRev, op.basePlaceRev)
                if (n.isDir && FilePath.isInside(op.to, op.from)) throw FilesError.Cycle()
                val toParts = FilePath.split(op.to)
                val parent = find(st.root, toParts.dropLast(1))?.takeIf { it.isDir } ?: throw FilesError.ParentMissing()
                val clash = parent.children.firstOrNull { !it.deleted && it !== n && FilesNames.collide(it.name, toParts.last(), names) }
                if (clash != null) { if (!op.replace || clash.isDir) throw FilesError.NameExists() else clash.deleted = true }
                n.parent?.children?.remove(n); n.parent = parent; n.name = toParts.last(); parent.children.add(n); n.placeRev++
                touch(st, n, "move"); n
            }
            is FileOp.Delete -> {
                val n = find(st.root, FilePath.split(op.path)) ?: throw FilesError.NotFound()
                checkBase(st, n, op.expectedItem, op.baseContentRev, op.basePlaceRev)
                if (n.isDir && n.children.any { !it.deleted }) {
                    if (op.baseDirRev == null) throw FilesError.DirRevRequired()
                    if (op.baseDirRev != n.dirRev) throw FilesError.Stale(json(n, st))
                }
                n.deleted = true; trashCounter++; st.trash.add(Triple(trashCounter, pathOf(n).ifEmpty { op.path }, n)); touch(st, n, "delete"); n
            }
            is FileOp.RestoreTrash -> {
                val t = st.trash.firstOrNull { it.first == op.trashId } ?: throw FilesError.NotFound()
                val parts = FilePath.split(t.second)
                val parent = find(st.root, parts.dropLast(1)) ?: throw FilesError.ParentMissing()
                if (parent.children.any { !it.deleted && FilesNames.collide(it.name, parts.last(), names) }) throw FilesError.NameExists()
                t.third.deleted = false; st.trash.remove(t); touch(st, t.third, "restore"); t.third
            }
        }
        st.opResults[op.opId] = OpRecord(op.opId, op.kind(), item.id, item.contentRev, item.placeRev, hashOf(item), item.deleted, clockSec())
        OpOutcome.Done(json(item, st))
    } catch (e: FilesError) { OpOutcome.Failed(e) }

    private fun FileOp.withOpId(opId: String): FileOp = when (this) {
        is FileOp.Mkdir -> copy(opId = opId); is FileOp.Move -> copy(opId = opId); is FileOp.Delete -> copy(opId = opId); is FileOp.RestoreTrash -> copy(opId = opId)
    }

    private fun FileOp.kind() = when (this) { is FileOp.Mkdir -> "mkdir"; is FileOp.Move -> "move"; is FileOp.Delete -> "delete"; is FileOp.RestoreTrash -> "restore" }

    private fun uploadFp(r: UploadRequest) = "upload|${r.path}|${r.size}|${r.hash.orEmpty()}"

    private fun checkPath(p: String) { if (FilePath.problem(p) != null) throw FilesError.InvalidName() }

    private fun checkBase(st: SpaceState, n: Node, expectedItem: String?, content: Long?, place: Long?) {
        if (expectedItem != null && expectedItem != n.id) throw FilesError.ItemMismatch(json(n, st))
        if ((content != null && content != n.contentRev) || (place != null && place != n.placeRev)) throw FilesError.Stale(json(n, st))
    }

    // ---- uploads ----
    override suspend fun openUpload(space: String, request: UploadRequest): UploadHandle {
        call("openUpload"); val st = spaceOf(space); requireWrite(st)
        checkPath(request.path)
        // like the server: a hash that is not 64 hex characters is refused up front, and `rejectHash` plays a server that predates the field
        if (request.hash != null && (rejectHash || !HASH_FORMAT.matches(request.hash))) throw FilesError.BadRequest("bad_request", "hash must be the BLAKE3 of the content as 64 hex characters")
        val quota = st.info.quotaBytes
        if (quota != null && used(st.root) + request.size > quota) throw FilesError.Quota(used(st.root), quota, request.size)
        if (st.opFingerprints[request.opId].let { it != null && it != uploadFp(request) }) throw FilesError.OpIdReused()
        uploadCounter++
        val id = "up" + uploadCounter.toString().padStart(4, '0')
        uploads["$space/$id"] = Upload(request)
        return UploadHandle(id, 0)
    }

    override suspend fun uploadOffset(space: String, uploadId: String): Long {
        call("uploadOffset"); return (uploads["$space/$uploadId"] ?: throw FilesError.NotFound("no such upload")).data.size.toLong()
    }

    override suspend fun appendUpload(space: String, uploadId: String, offset: Long, bytes: ByteArray): Long {
        call("appendUpload")
        val u = uploads["$space/$uploadId"] ?: throw FilesError.NotFound("no such upload")
        if (offset != u.data.size.toLong()) throw FilesError.OffsetMismatch(u.data.size.toLong())
        if (u.data.size + bytes.size > u.request.size) throw FilesError.SizeMismatch()
        u.data += bytes
        return u.data.size.toLong()
    }

    override suspend fun commitUpload(space: String, uploadId: String): FileItem {
        call("commitUpload")
        if (hangOnCommit) kotlinx.coroutines.awaitCancellation()
        val st = spaceOf(space)
        val u = uploads["$space/$uploadId"] ?: throw FilesError.NotFound("no such upload")
        val r = u.request
        if (u.data.size.toLong() != r.size) throw FilesError.SizeMismatch()
        // the server checks the bytes it received against the hash that was declared, not only their number
        if (r.hash != null && !r.hash.equals(Blake3.hex(Blake3.hash(u.data)), ignoreCase = true)) { uploads.remove("$space/$uploadId"); throw FilesError.HashMismatch() }
        if (st.opFingerprints[r.opId].let { it != null && it != uploadFp(r) }) throw FilesError.OpIdReused()
        st.opResults[r.opId]?.let { rec -> uploads.remove("$space/$uploadId"); return json(findById(st.root, rec.item.orEmpty()) ?: throw FilesError.NotFound(), st) }
        val parts = FilePath.split(r.path)
        val parent = find(st.root, parts.dropLast(1))?.takeIf { it.isDir } ?: mkdirs(st, parts.dropLast(1))
        val existing = parent.children.firstOrNull { !it.deleted && FilesNames.collide(it.name, parts.last(), names) }
        val node: Node
        if (existing != null) {
            if (r.createOnly) throw FilesError.NameExists()
            if (existing.isDir) throw FilesError.NameExists()
            if ((r.baseContentRev != null && r.baseContentRev != existing.contentRev) || (r.basePlaceRev != null && r.basePlaceRev != existing.placeRev)) throw FilesError.Stale(json(existing, st))
            val keepName = existing.name
            if (existing.bytes.contentEquals(u.data)) { node = existing } else {
                st.versions.getOrPut(existing.id) { ArrayList() }.add(FileVersion((st.versions[existing.id]?.size ?: 0) + 1L, existing.contentRev, existing.bytes.size.toLong(), clockSec()))
                existing.bytes = u.data; existing.contentRev++; existing.name = keepName; touch(st, existing, "modify"); node = existing
            }
        } else {
            node = Node(newId(), parts.last(), false, parent, u.data).also { parent.children.add(it); touch(st, it, "create") }
        }
        st.opFingerprints[r.opId] = uploadFp(r)
        st.opResults[r.opId] = OpRecord(r.opId, "upload", node.id, node.contentRev, node.placeRev, hashOf(node), false, clockSec())
        uploads.remove("$space/$uploadId")
        if (loseNextCommitAnswer) { loseNextCommitAnswer = false; throw FilesError.Unreachable("response lost") }
        return json(node, st)
    }

    override suspend fun abortUpload(space: String, uploadId: String) { call("abortUpload"); uploads.remove("$space/$uploadId") }

    override suspend fun opStatus(space: String, opId: String, sentAtSec: Long?, epoch: Long?): OpStatus {
        call("opStatus"); val st = spaceOf(space)
        st.opResults[opId]?.let { return OpStatus.Applied(it) }
        val expired = (sentAtSec != null && sentAtSec <= opFloorSec) || (epoch != null && epoch != st.epoch)
        return if (expired) OpStatus.Expired(opFloorSec) else OpStatus.NotApplied(opFloorSec)
    }

    override suspend fun changes(space: String, cursor: String?, limit: Int): ChangesPage {
        call("changes"); val st = spaceOf(space)
        val from = cursor?.let { c ->
            val (e, s) = c.split('.').let { it.getOrNull(0)?.toLongOrNull() to it.getOrNull(1)?.toLongOrNull() }
            if (e != st.epoch || s == null) throw FilesError.Resync(st.epoch, seq, "${st.epoch}.$seq")
            s
        } ?: 0L
        val rows = st.journal.filter { it.seq > from }.take(limit)
        val last = rows.lastOrNull()?.seq ?: from
        return ChangesPage(st.epoch, "${st.epoch}.$last", seq, last < seq, rows)
    }

    override suspend fun versions(space: String, id: String): List<FileVersion> { call("versions"); return spaceOf(space).versions[id].orEmpty() }
    override suspend fun restoreVersion(space: String, versionId: Long): FileItem { call("restoreVersion"); throw FilesError.Unsupported("not in the fake") }
    override suspend fun trash(space: String): List<TrashEntry> { call("trash"); return spaceOf(space).trash.map { TrashEntry(it.first, it.second, it.third.bytes.size.toLong(), it.third.isDir, clockSec()) } }

    // ---- sharing ----
    override suspend fun members(space: String): MembersResponse {
        call("members"); val st = spaceOf(space)
        if (!st.info.manage) throw FilesError.Forbidden("only the owner sees the members")
        return MembersResponse(st.info.scope, st.members.map { Member(it.key, it.value.wire, st.info.scope, clockSec()) })
    }

    override suspend fun setMember(space: String, member: String, role: SpaceRole) {
        call("setMember"); val st = spaceOf(space)
        if (!st.info.manage) throw FilesError.Forbidden("only the owner shares")
        if (role == SpaceRole.OWNER) throw FilesError.BadRequest("bad_request", "role is read or write")
        st.members[member] = role
    }

    override suspend fun removeMember(space: String, member: String) {
        call("removeMember"); val st = spaceOf(space)
        if (!st.info.manage) throw FilesError.Forbidden("only the owner shares")
        st.members.remove(member)
    }

    override suspend fun purgeTrash(space: String, id: Long?) {
        call("purgeTrash"); val st = spaceOf(space)
        if (!st.info.writable) throw FilesError.Forbidden("read only")
        if (id == null) st.trash.clear() else if (!st.trash.removeAll { it.first == id }) throw FilesError.NotFound("no such trash entry")
    }

    // ---- links in a project folder and favourites (SPEC 1012): the server's rules, in memory ----
    /** A space of kind `projects`, owned by the caller. A link can only live in a folder of one. */
    fun addProjectsSpace(name: String) = addSpace(name, "demo", SpaceRole.OWNER, null, kind = "projects")

    /** The path of a folder (names from the root), for tests that need an id: `idOf("personal", "Taxes/2025")`. */
    fun idOf(space: String, path: String): String? =
        FilePath.split(path).fold(spaceOf(space).root as Node?) { n, seg -> n?.children?.firstOrNull { !it.deleted && it.name == seg } }?.id

    private class LinkRow(val id: Long, val space: String, val folder: String, val targetSpace: String, val target: String, var label: String)
    private val linkRows = ArrayList<LinkRow>()
    private class FavRow(val id: Long, val space: String, val folder: String, val label: String)
    private val favRows = ArrayList<FavRow>()
    private var linkIds = 0L
    /** Folder ids the caller may NOT read, as the server would judge them: their links and favourites resolve to `unavailable`. */
    val unreadable = HashSet<String>()

    private fun target(space: String, id: String): LinkTarget? {
        val st = spaces[space] ?: return null
        val n = findById(st.root, id)?.takeIf { it.isDir && it.parent != null && id !in unreadable } ?: return null
        return LinkTarget(space, n.id, n.name, n.parent?.takeIf { it.parent != null }?.name ?: space)
    }

    override suspend fun folderLinks(space: String, folderId: String): LinksResponse {
        call("folderLinks"); val st = spaceOf(space); val f = folderOf(st, folderId)
        val rows = linkRows.filter { it.space == space && it.folder == f.id }.map {
            val t = target(it.targetSpace, it.target)
            FolderLink(it.id, it.label, if (t != null) "ok" else "unavailable", t, if (st.info.writable) "demo" else null, clockSec())
        }
        return LinksResponse(f.id, st.info.writable, rows)
    }

    override suspend fun addFolderLink(space: String, folderId: String, targetSpace: String, target: String, label: String?, allowShared: Boolean): FolderLink {
        call("addFolderLink"); val st = spaceOf(space)
        if (st.info.kind != "projects") throw FilesError.BadRequest("not_a_folder", "a link lives in a Projects space")
        if (!st.info.writable) throw FilesError.Forbidden("read-only access to this folder")
        val f = folderOf(st, folderId)
        val t = target(targetSpace, target) ?: throw FilesError.NotFound("no such folder")
        if (!spaceOf(targetSpace).info.manage && !allowShared) throw FilesError.Forbidden("that folder is shared with you, not yours: confirm to link it")
        if (linkRows.any { it.space == space && it.folder == f.id && it.targetSpace == targetSpace && it.target == target }) throw FilesError.NameExists("this folder is already linked here")
        val row = LinkRow(++linkIds, space, f.id, targetSpace, target, label?.takeIf { it.isNotBlank() } ?: t.name)
        linkRows.add(row)
        return FolderLink(row.id, row.label, "ok", t, "demo", clockSec())
    }

    override suspend fun removeFolderLink(space: String, folderId: String, linkId: Long) {
        call("removeFolderLink"); val st = spaceOf(space)
        if (!st.info.writable) throw FilesError.Forbidden("read-only access to this folder")
        if (!linkRows.removeAll { it.id == linkId && it.space == space && it.folder == folderId }) throw FilesError.NotFound("no such link")
    }

    override suspend fun favourites(): List<FavouriteFolder> {
        call("favourites")
        return favRows.map { val t = target(it.space, it.folder); FavouriteFolder(it.id, it.label, if (t != null) "ok" else "unavailable", t, clockSec()) }
    }

    override suspend fun addFavourite(space: String, folderId: String, label: String?): FavouriteFolder {
        call("addFavourite"); val t = target(space, folderId) ?: throw FilesError.NotFound("no such folder")
        if (favRows.any { it.space == space && it.folder == folderId }) throw FilesError.NameExists("already a favourite")
        val row = FavRow(++linkIds, space, folderId, label?.takeIf { it.isNotBlank() } ?: t.name)
        favRows.add(row)
        return FavouriteFolder(row.id, row.label, "ok", t, clockSec())
    }

    override suspend fun removeFavourite(id: Long) {
        call("removeFavourite")
        if (!favRows.removeAll { it.id == id }) throw FilesError.NotFound("no such favourite")
    }

    // ---- sharing one folder ----
    private fun folderOf(st: SpaceState, id: String): Node {
        fun walk(n: Node): Node? = if (n.id == id) n else n.children.filter { !it.deleted }.firstNotNullOfOrNull { walk(it) }
        return walk(st.root)?.takeIf { it.isDir && it.parent != null } ?: throw FilesError.NotFound("no such folder")
    }

    override suspend fun folderMembers(space: String, folderId: String): FolderMembers {
        call("folderMembers"); val st = spaceOf(space)
        if (!st.info.manage) throw FilesError.Forbidden("only the owner sees who has a folder")
        val f = folderOf(st, folderId)
        val above = ArrayList<InheritedGrant>()
        var a = f.parent
        while (a != null && a.parent != null) {
            val up: Node = a
            st.folderMembers[up.id]?.forEach { (m, r) -> above.add(InheritedGrant(m, r.wire, kotlinx.serialization.json.buildJsonObject { put("id", kotlinx.serialization.json.JsonPrimitive(up.id)); put("name", kotlinx.serialization.json.JsonPrimitive(up.name)) })) }
            a = up.parent
        }
        st.members.forEach { (m, r) -> above.add(InheritedGrant(m, r.wire, kotlinx.serialization.json.JsonPrimitive("space"))) }
        return FolderMembers(st.info.scope, f.id, st.folderMembers[f.id].orEmpty().map { FolderGrant(it.key, it.value.wire, st.info.scope, clockSec()) }, above)
    }

    override suspend fun setFolderMember(space: String, folderId: String, member: String, role: SpaceRole) {
        call("setFolderMember"); val st = spaceOf(space)
        if (!st.info.manage) throw FilesError.Forbidden("only the owner shares")
        if (role != SpaceRole.READ && role != SpaceRole.WRITE) throw FilesError.BadRequest("bad_request", "role is read or write")
        if (member == st.info.scope) throw FilesError.BadRequest("bad_request", "that is not a scope that can be a member")
        st.folderMembers.getOrPut(folderOf(st, folderId).id) { LinkedHashMap() }[member] = role
    }

    override suspend fun removeFolderMember(space: String, folderId: String, member: String) {
        call("removeFolderMember"); val st = spaceOf(space)
        if (!st.info.manage) throw FilesError.Forbidden("only the owner shares")
        if (st.folderMembers[folderOf(st, folderId).id]?.remove(member) == null) throw FilesError.NotFound("no such member")
    }

    // ---- sharing with an answer, and devices (INVITATIONS) ----
    private val received = ArrayList<Invitation>()
    private val sent = ArrayList<Invitation>()
    private val deviceRows = ArrayList<DeviceInfo>(listOf(
        DeviceInfo(1, "Pixel phone", "alice", "alice", false, clockSec() - 1_000_000L, clockSec()),
        DeviceInfo(2, "Old tablet", "alice", "alice", true, clockSec() - 10_000_000L, null),
    ))
    private var offerCounter = 100L

    /** Test and demo setup: [from] offered something to the caller. */
    fun receiveOffer(from: String, space: String, name: String, role: SpaceRole, folderId: String? = null): Invitation {
        offerCounter++
        val inv = Invitation(offerCounter, if (folderId != null) "folder" else "space", space, folderId, name, role.wire, "pending", clockSec(), clockSec() + 30L * 86_400, from = from)
        received.add(inv)
        return inv
    }

    override suspend fun invitations(): InvitationsResponse {
        call("invitations")
        return InvitationsResponse(received.filter { it.status == "pending" }, sent.toList())
    }

    override suspend fun offerShare(space: String, member: String, role: SpaceRole, folderId: String?) {
        call("offerShare"); val st = spaceOf(space)
        if (!st.info.manage) throw FilesError.Forbidden("only the owner shares")
        if (role != SpaceRole.READ && role != SpaceRole.WRITE) throw FilesError.BadRequest("bad_request", "role is read or write")
        if (member == st.info.scope) throw FilesError.BadRequest("bad_request", "that is not a person that can be offered a share")
        if (sent.any { it.status == "pending" && it.space == space && it.item == folderId && it.member == member }) throw FilesError.BadRequest("already_offered", "already offered")
        val name = if (folderId != null) folderOf(st, folderId).name else space
        offerCounter++
        sent.add(Invitation(offerCounter, if (folderId != null) "folder" else "space", space, folderId, name, role.wire, "pending", clockSec(), clockSec() + 30L * 86_400, member = member))
    }

    override suspend fun answerInvitation(id: Long, accept: Boolean) {
        call("answerInvitation")
        val i = received.indexOfFirst { it.id == id && it.status == "pending" }
        if (i < 0) throw FilesError.NotFound("no such invitation")
        received[i] = received[i].copy(status = if (accept) "accepted" else "declined")
    }

    override suspend fun withdrawInvitation(id: Long) {
        call("withdrawInvitation")
        val i = sent.indexOfFirst { it.id == id && it.status == "pending" }
        if (i < 0) throw FilesError.NotFound("no such invitation")
        sent[i] = sent[i].copy(status = "revoked")
    }

    override suspend fun devices(): List<DeviceInfo> { call("devices"); return deviceRows.toList() }

    override suspend fun revokeDevice(id: Long) {
        call("revokeDevice")
        val i = deviceRows.indexOfFirst { it.id == id && !it.revoked }
        if (i < 0) throw FilesError.NotFound("no such device")
        deviceRows[i] = deviceRows[i].copy(revoked = true)
    }

    // ---- public links ----
    private fun linkOf(id: String): LinkState {
        val l = links.firstOrNull { it.link.id == id } ?: throw FilesError.NotFound("no such share")
        // visible to a person who manages the space it came from (the fake has one caller)
        if (!spaceOf(l.spaceName).info.manage) throw FilesError.NotFound("no such share")
        return l
    }

    private fun hasName(n: Node, name: String): Boolean = n.name == name || n.children.any { !it.deleted && hasName(it, name) }

    private fun shown(l: LinkState): ShareLink {
        val now = clockSec()
        return l.link.copy(state = if (l.link.state == ShareRules.STATE_ACTIVE && l.link.expires <= now) ShareRules.STATE_EXPIRED else l.link.state)
    }

    override suspend fun shareLinks(): List<ShareLink> {
        call("shareLinks")
        return links.filter { spaceOf(it.spaceName).info.manage }.map { shown(it) }.sortedByDescending { it.created }
    }

    override suspend fun createShareLink(space: String, items: List<String>, options: ShareOptions): CreatedShare {
        call("createShareLink")
        val st = spaceOf(space)
        if (space in folderOnlySpaces) throw FilesError.NotFound("no such space")
        if (!st.info.manage) throw FilesError.Forbidden("only the owner of this space can publish a link outside")
        if (items.isEmpty() || items.size > ShareRules.MAX_ITEMS) throw FilesError.BadRequest("bad_request", "items must have between 1 and 50 entries")
        if (options.days !in ShareRules.MIN_DAYS..shareSettingsNow.maxDays) throw FilesError.BadRequest("bad_request", "days must be 1 to ${shareSettingsNow.maxDays}")
        if (options.password != null && options.password.length < ShareRules.MIN_PASSWORD) throw FilesError.BadRequest("bad_request", "password too short")
        val nodes = items.map { id ->
            fun walk(n: Node): Node? = if (n.id == id && !n.deleted) n else n.children.firstNotNullOfOrNull { walk(it) }
            walk(st.root) ?: throw FilesError.NotFound("no such item")
        }
        fun count(n: Node): Int = if (n.isDir) n.children.filter { !it.deleted }.sumOf { count(it) } else 1
        fun total(n: Node): Long = used(n)
        infectedName?.let { bad -> if (nodes.any { hasName(it, bad) }) throw FilesError.Other("blocked", 422, "the scan refused `$bad`") }
        if (scanDown && !scanOff) throw FilesError.Other("scan_unavailable", 503, "the virus scanner does not answer")
        val overLimit = unscannableName?.let { big -> nodes.any { hasName(it, big) } } == true
        if (overLimit && overLimitBlocks && !scanOff) throw FilesError.Other("unscanned", 422, "`$unscannableName` is too big to scan")
        linkCounter++
        val now = clockSec()
        val id = "fakeLink" + linkCounter.toString().padStart(14, '0')
        val pw = options.password ?: ("Gen-Pass-Fake-" + linkCounter.toString().padStart(2, '0'))
        val title = options.title.ifBlank { nodes.first().name + if (nodes.size > 1) " +${nodes.size - 1}" else "" }
        val scan = if (scanOff || overLimit) ShareRules.SCAN_UNSCANNED else ShareRules.SCAN_CLEAN
        val link = ShareLink(id, "files", title, ShareRules.STATE_ACTIVE, now, now + options.days * ShareRules.DAY_SEC, nodes.sumOf { total(it) }, nodes.sumOf { count(it) }, null, if (options.viewOnly) "view" else "download", scan, space)
        links.add(LinkState(link, space, pw))
        return CreatedShare(id, "/files/$id", title, link.expires, link.entries, link.bytes, scan, if (options.password == null) pw else null)
    }

    override suspend fun updateShareLink(id: String, days: Int?, regeneratePassword: Boolean): ShareLink {
        call("updateShareLink")
        val l = linkOf(id)
        val now = clockSec()
        if (l.link.state != ShareRules.STATE_ACTIVE || l.link.expires <= now) throw FilesError.Other("not_active", 409, "the share is no longer active")
        if (days == null && !regeneratePassword) throw FilesError.BadRequest("bad_request", "nothing to change")
        var out = l.link
        if (days != null) {
            if (days !in ShareRules.MIN_DAYS..shareSettingsNow.maxDays) throw FilesError.BadRequest("bad_request", "days must be 1 to ${shareSettingsNow.maxDays}")
            val wanted = now + days * ShareRules.DAY_SEC
            val capped = minOf(wanted, l.link.created + shareLifeCapDays * ShareRules.DAY_SEC)
            if (wanted > l.link.expires && capped <= l.link.expires) throw FilesError.Other("lifetime_cap", 409, "this link already has the longest life it can have")
            out = out.copy(expires = capped)
        }
        l.link = out
        if (regeneratePassword) { l.password = "Regen-Pass-Fake-" + (++linkCounter); return shown(l).copy(password = l.password) }
        return shown(l)
    }

    override suspend fun revokeShareLink(id: String): ShareLink {
        call("revokeShareLink")
        val l = linkOf(id)
        if (l.link.state == ShareRules.STATE_ACTIVE) l.link = l.link.copy(state = ShareRules.STATE_REVOKED)
        return shown(l)
    }

    override suspend fun shareConfig(): ShareConfig {
        call("shareConfig")
        if (!shareConfigRoute) throw FilesError.NotFound("no such route")
        val c = shareSettingsNow
        val active = links.count { it.link.state == ShareRules.STATE_ACTIVE }.toLong()
        return ShareConfig(1, c.defaultDays.coerceAtMost(c.maxDays), c.maxDays, c.scan, c.overLimit, null, shareCallerLimits, ShareUsage(active, links.sumOf { it.link.bytes }))
    }

    override suspend fun shareSettings(): ShareSettingsView {
        call("shareSettings")
        if (!shareAdmin) throw FilesError.Forbidden("only the administrator of this server changes these settings")
        return ShareSettingsView(shareSettingsNow, shareEnvironment, ShareCeilings(ShareRules.MAX_DAYS, 100_000_000, 1_000_000, 100))
    }

    override suspend fun patchShareSettings(body: kotlinx.serialization.json.JsonObject): ShareSettingsView {
        call("patchShareSettings")
        if (!shareAdmin) throw FilesError.Forbidden("only the administrator of this server changes these settings")
        var v = shareSettingsNow
        for ((k, e) in body) {
            val n = (e as? kotlinx.serialization.json.JsonPrimitive)
            when (k) {
                "default_days" -> v = v.copy(defaultDays = n?.content?.toIntOrNull() ?: throw FilesError.BadRequest("bad_request", "default_days"))
                "max_days" -> v = v.copy(maxDays = n?.content?.toIntOrNull() ?: throw FilesError.BadRequest("bad_request", "max_days"))
                "max_mb" -> v = v.copy(maxMb = n?.content?.toLongOrNull() ?: throw FilesError.BadRequest("bad_request", "max_mb"))
                "quota_mb" -> v = v.copy(quotaMb = n?.content?.toLongOrNull() ?: throw FilesError.BadRequest("bad_request", "quota_mb"))
                "max_active" -> v = v.copy(maxActive = n?.content?.toLongOrNull() ?: throw FilesError.BadRequest("bad_request", "max_active"))
                "over_limit" -> v = v.copy(overLimit = n?.content ?: throw FilesError.BadRequest("bad_request", "over_limit"))
                "scan" -> { if (n?.content != "true") throw FilesError.BadRequest("bad_request", "scan can only be set to true"); v = v.copy(scan = true) }
                else -> throw FilesError.BadRequest("bad_request", "unknown setting `$k`")
            }
        }
        if (v.maxDays !in 1..ShareRules.MAX_DAYS || v.defaultDays !in 1..v.maxDays) throw FilesError.BadRequest("bad_request", "default_days cannot be above max_days")
        shareSettingsNow = v
        return shareSettings()
    }

    // ---- editing office documents (EDIT_OFFICE): the server's rules, no editor ----
    /** The editor does not answer: a session is refused 503 `editor_unavailable` (the server fails closed, no token). */
    var editorDown = false
    /** Files bigger than this are refused 413 `too_large` for the editor. */
    var editorMaxBytes = 50_000_000L
    /** Life of a token in seconds, as the server's `ERI_FILES_WOPI_TOKEN_TTL_SECS`. */
    var editorTokenSecs = 600L
    /** The (space, item, mode) of every session minted, in order: a test reads how often a renewal asked. */
    val editSessions = ArrayList<Triple<String, String, EditMode>>()
    private var tokenCounter = 0

    override suspend fun editSession(space: String, id: String, mode: EditMode): EditSession {
        call("editSession")
        if (Capability.EDIT_OFFICE !in capabilities) throw FilesError.NotFound("no such route")
        val st = spaceOf(space)
        val n = findById(st.root, id)?.takeIf { inShared(space, st, it) } ?: throw FilesError.NotFound("no such item")
        if (n.isDir) throw FilesError.Other("unsupported_type", 415, "not a file")
        if (mode == EditMode.EDIT && !st.info.writable) throw FilesError.Forbidden("read only")
        if (editorDown) throw FilesError.Other("editor_unavailable", 503, "the document editor does not answer")
        if (!OfficeEditing.editable(n.name)) throw FilesError.Other("unsupported_type", 415, "not opened in the editor")
        if (n.bytes.size > editorMaxBytes) throw FilesError.TooLarge("too big for the editor")
        editSessions.add(Triple(space, id, mode))
        tokenCounter++
        val exp = clockSec() + editorTokenSecs
        val tok = "wopi_fake_$tokenCounter"
        val action = "https://editor.example.org/browser/abc/cool.html?WOPISrc=https%3A%2F%2Ffiles.example.org%2Fwopi%2Ffiles%2F$id"
        return EditSession(
            editorUrl = "$action&access_token=$tok&access_token_ttl=${exp * 1000}", expiresAt = exp, accessToken = tok, accessTokenTtl = exp * 1000,
            wopiSrc = "https://files.example.org/wopi/files/$id", mode = mode.wire,
            form = EditForm(action, "POST", mapOf("access_token" to kotlinx.serialization.json.JsonPrimitive(tok), "access_token_ttl" to kotlinx.serialization.json.JsonPrimitive(exp * 1000))),
        )
    }

    override suspend fun newOfficeDocument(space: String, name: String, parent: String?): FileItem {
        call("newOfficeDocument")
        if (Capability.EDIT_OFFICE !in capabilities) throw FilesError.NotFound("no such route")
        val st = spaceOf(space)
        requireWrite(st)
        if (OfficeEditing.extension(name) !in setOf("docx", "xlsx", "pptx")) throw FilesError.BadRequest("bad_request", "only docx, xlsx or pptx")
        val dir = if (parent == null) st.root else findById(st.root, parent)?.takeIf { it.isDir } ?: throw FilesError.NotFound("no such folder")
        if (dir.children.any { !it.deleted && FilesNames.collide(it.name, name, names) }) throw FilesError.NameExists()
        val node = Node(newId(), name, false, dir, "PK blank ${OfficeEditing.extension(name)}".encodeToByteArray())
        dir.children.add(node); touch(st, node, "create")
        return json(node, st)
    }

    /** What the editor does when the person saves: a new revision of the file (the old content becomes a version). */
    fun editorSaves(space: String, id: String, bytes: ByteArray) {
        val st = spaceOf(space)
        val n = findById(st.root, id) ?: throw FilesError.NotFound("no such item")
        st.versions.getOrPut(n.id) { ArrayList() }.add(FileVersion((st.versions[n.id]?.size ?: 0) + 1L, n.contentRev, n.bytes.size.toLong(), clockSec()))
        n.bytes = bytes; n.contentRev++; touch(st, n, "modify")
    }

}

private val HASH_FORMAT = Regex("[0-9a-fA-F]{64}")
