// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.wiki

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The pure logic, ported from `eri-brain-dashboard/tests/wikipage-model.test.mjs`. */
class WikiLogicTest {
    private val id = "01JABCDEFGHJKMNPQRSTVWXYZ0"
    private val pr = "pr_01JABCDEFGHJKMNPQRSTVWXYZ0"

    @Test fun idsAndDeepLinksAreValidated() {
        assertTrue(WikiLogic.isPageId(id))
        assertFalse(WikiLogic.isPageId("nope"))
        assertFalse(WikiLogic.isPageId("../etc/passwd"))
        assertTrue(WikiLogic.isProjectId(pr))
        assertFalse(WikiLogic.isProjectId("pr_../x"))
        assertEquals(id, WikiLogic.pageIdFromLink("brain://wiki/$id"))
        assertEquals(id, WikiLogic.pageIdFromLink("brain://wiki/$id?x=1"))
        assertNull(WikiLogic.pageIdFromLink("brain://wiki/not-an-id"))
        assertNull(WikiLogic.pageIdFromLink("brain://chat/$id"))
        assertEquals("brain://wiki/$id", WikiLogic.pageLink(id))
        assertNull(WikiLogic.pageLink("x"))
    }

    @Test fun groupsAreServerHomeProjectsThenTheRest() {
        val ws = listOf(
            WikiInfo("personal:a", "s", kind = "server"), WikiInfo("shared:family", "h", kind = "home"),
            WikiInfo("ws_X", "p", title = "Plan", kind = "work-project", projectId = pr),
            WikiInfo("ws_X", "q", title = "Plan 2", kind = "custom", projectId = pr),
            WikiInfo("personal:a", "c", kind = "custom"),
        )
        val g = WikiLogic.groupWikis(ws, mapOf(pr to "Acme"))
        assertEquals(4, g.size)
        assertTrue(g[0] is WikiLogic.Group.Server)
        assertTrue(g[1] is WikiLogic.Group.Home)
        val project = g[2] as WikiLogic.Group.Project
        assertEquals("Acme", project.title)
        assertEquals(2, project.wikis.size)
        assertTrue(g[3] is WikiLogic.Group.Other)
        assertEquals("Plan", (WikiLogic.groupWikis(ws)[2] as WikiLogic.Group.Project).title)
    }

    private val tree = listOf(
        TreeNode(id = "A", title = "A", children = listOf(
            TreeNode(path = "a/f", title = "f", folder = true, children = listOf(TreeNode(id = "C", title = "C"))),
        )),
    )

    @Test fun treeRowsBreadcrumbsAndAncestors() {
        assertEquals(listOf("A", "f", "C"), WikiLogic.breadcrumbs(tree, "C"))
        val rows = WikiLogic.flattenTree(tree, setOf("A", "a/f"))
        assertEquals(listOf("A" to 0, "f" to 1, "C" to 2), rows.map { it.node.title to it.depth })
        assertEquals(listOf("A"), WikiLogic.flattenTree(tree, emptySet()).map { it.node.title })
        assertTrue(WikiLogic.flattenTree(tree, emptySet()).first().hasKids)
        assertEquals(setOf("A", "a/f"), WikiLogic.ancestorKeys(tree, "C"))
        assertEquals(emptyList(), WikiLogic.breadcrumbs(tree, "missing"))
        assertEquals(listOf("A", "C"), WikiLogic.pagesOf(tree).map { it.title })
    }

    @Test fun linkifyResolvesLeavesCodeAloneAndOffersToCreate() {
        val out = WikiLogic.linkify(
            "see [[Disk|the disk]] and [[Nope]] and `[[code]]`\n```\n[[fenced]]\n```\n![[Embed]]",
            listOf(OutgoingLink(targetText = "Disk", id = id, resolved = true)),
        )
        assertTrue(out.contains("[the disk](${WikiLogic.LINK_OPEN}$id)"))
        assertTrue(out.contains("[Nope](${WikiLogic.LINK_NEW}Nope)"))
        assertTrue(out.contains("`[[code]]`") && out.contains("[[fenced]]"))
        assertTrue(out.endsWith("_Embed_"))
        assertEquals(WikiLogic.HrefTarget.NewPage("Two words"), WikiLogic.targetOfHref(WikiLogic.LINK_NEW + "Two%20words"))
        assertEquals(WikiLogic.HrefTarget.Page(id), WikiLogic.targetOfHref(WikiLogic.LINK_OPEN + id))
        assertNull(WikiLogic.targetOfHref("https://example.com/"))
        assertNull(WikiLogic.targetOfHref(WikiLogic.LINK_OPEN + "bad"))
    }

    @Test fun linkifyEncodesTitlesWithSpacesAndParens() {
        val out = WikiLogic.linkify("[[Disk (old) swap]]", emptyList())
        assertEquals("[Disk (old) swap](${WikiLogic.LINK_NEW}Disk%20%28old%29%20swap)", out)
        assertEquals(WikiLogic.HrefTarget.NewPage("Disk (old) swap"), WikiLogic.targetOfHref(out.substringAfter("](").removeSuffix(")")))
    }

    @Test fun chipsAndSuggestions() {
        val chips = WikiLogic.queryChips("disk tag:runbook -status:done")
        assertEquals(listOf(Triple("tag", "runbook", false), Triple("status", "done", true)), chips.map { Triple(it.op, it.value, it.negated) })
        assertEquals("a b", WikiLogic.queryChips("""path:"a b"""").single().value)
        val pages = listOf(WikiPage("1", title = "Disk replacement", aliases = listOf("HDD swap")), WikiPage("2", title = "Router"))
        assertEquals(listOf("1" to "HDD swap"), WikiLogic.suggestLinks(pages, "hdd").map { it.id to it.via })
        assertEquals(listOf("1"), WikiLogic.suggestLinks(pages, "dis").map { it.id })
        assertEquals(emptyList(), WikiLogic.suggestLinks(pages, ""))
    }

    @Test fun wikilinkCompletionInTheEditor() {
        assertEquals("Di", WikiLogic.openWikilinkFragment("see [[Di", 8))
        assertNull(WikiLogic.openWikilinkFragment("see [[Done]] x", 14))
        assertNull(WikiLogic.openWikilinkFragment("no link", 7))
        val (t, caret) = WikiLogic.completeWikilink("see [[Di and more", 8, "Disk")
        assertEquals("see [[Disk]] and more", t)
        assertEquals(12, caret)
    }

    @Test fun errorCodesMapToKinds() {
        assertEquals(WikiLogic.WikiError.Stale, WikiLogic.errorKind("wiki.stale"))
        assertEquals(WikiLogic.WikiError.Disabled, WikiLogic.errorKind("wiki.disabled", 404))
        assertEquals(WikiLogic.WikiError.Offline, WikiLogic.errorKind("network", 0))
        assertEquals(WikiLogic.WikiError.Unauthorized, WikiLogic.errorKind("http_401", 401))
        assertEquals(WikiLogic.WikiError.Other, WikiLogic.errorKind("other", 500))
        val same = WikiLogic.resolveStale("a ", WikiPage("x", rev = 3, body = "a"))
        assertTrue(same.same)
        assertEquals(3, same.rev)
        assertFalse(WikiLogic.resolveStale("mine", WikiPage("x", rev = 4, body = "theirs")).same)
    }

    private fun node(id: String?, title: String, vararg kids: TreeNode) = TreeNode(id = id, title = title, path = title, children = kids.toList())

    @Test fun childrenSiblingsAndParentFollowTheTree() {
        val a = "01JABCDEFGHJKMNPQRSTVWXYZ1"; val b = "01JABCDEFGHJKMNPQRSTVWXYZ2"; val c = "01JABCDEFGHJKMNPQRSTVWXYZ3"; val d = "01JABCDEFGHJKMNPQRSTVWXYZ4"
        val tree = listOf(node(a, "Cars", node(null, "bare", node(b, "Inside")), node(c, "Kia", node(d, "Manual"))), node(id, "Other"))
        assertEquals(listOf("bare", "Kia"), WikiLogic.childrenOf(tree, a).map { it.title })
        assertEquals(emptyList(), WikiLogic.childrenOf(tree, d))
        assertEquals(a, WikiLogic.parentPage(tree, c)?.id)
        // a bare folder is skipped: the parent of a page inside it is the page above the folder
        assertEquals(a, WikiLogic.parentPage(tree, b)?.id)
        assertNull(WikiLogic.parentPage(tree, a))
        assertEquals(null to id, WikiLogic.siblingsOf(tree, a).let { it.previous?.id to it.next?.id })
        assertEquals(a to null, WikiLogic.siblingsOf(tree, id).let { it.previous?.id to it.next?.id })
        // a bare folder opens in place; a page child does not
        val rows = WikiLogic.childRows(WikiLogic.childrenOf(tree, a), setOf("bare"))
        assertEquals(listOf("bare", "Inside", "Kia"), rows.map { it.node.title })
        assertEquals(listOf(0, 1, 0), rows.map { it.depth })
        assertEquals(listOf("bare", "Kia"), WikiLogic.childRows(WikiLogic.childrenOf(tree, a), emptySet()).map { it.node.title })
    }

    @Test fun siyuanPagesAreReadOnlyMirrors() {
        val p = WikiPage(id = id, props = mapOf("source" to kotlinx.serialization.json.JsonPrimitive("SiYuan")))
        assertTrue(WikiLogic.isSiyuanSource(p, null))
        assertFalse(WikiLogic.isSiyuanSource(WikiPage(id = id), null))
        assertTrue(WikiLogic.isSiyuanSource(WikiPage(id = id), WikiInfo(space = "s", slug = "x", kind = "siyuan")))
    }

    @Test fun creationRules() {
        fun w(kind: String, writable: Boolean = true) = WikiInfo(space = "personal:a", slug = "x", kind = kind, writable = writable)
        assertTrue(WikiLogic.canCreateIn(w("custom")))
        assertFalse(WikiLogic.canCreateIn(w("custom", writable = false)))
        assertFalse(WikiLogic.canCreateIn(w("reference")))
        assertFalse(WikiLogic.canCreateIn(w("siyuan")))
        assertFalse(WikiLogic.canCreateIn(null))
        assertEquals("a b", WikiLogic.cleanTitle("  a \n  b  "))
        assertEquals("casa-nostra-e-citta", WikiLogic.slugify("Casa nostra è Città!"))
        assertEquals("wiki", WikiLogic.slugify("???"))
        assertEquals(40, WikiLogic.slugify("x".repeat(100)).length)
        assertEquals("a", WikiLogic.uniqueSlug("a", setOf("b")))
        assertEquals("a-3", WikiLogic.uniqueSlug("a", setOf("a", "a-2")))
        assertEquals("personal", WikiLogic.spaceKind("personal:enrico"))
        assertEquals("work", WikiLogic.spaceKind("ws_01H"))
        assertEquals("family", WikiLogic.spaceName("shared:family"))
        val tree = listOf(TreeNode(id = id, title = "Disk", path = "disk", children = listOf(TreeNode(id = "01JABCDEFGHJKMNPQRSTVWXYZ1", title = "Child", path = "disk/child"))),
            TreeNode(title = "Folder", path = "folder", folder = true, children = listOf(TreeNode(id = "01JABCDEFGHJKMNPQRSTVWXYZ2", title = "In folder", path = "folder/in"))))
        assertTrue(WikiLogic.titleTaken(tree, null, " disk "))
        assertFalse(WikiLogic.titleTaken(tree, null, "Child"))
        assertTrue(WikiLogic.titleTaken(tree, id, "child"))
        assertTrue(WikiLogic.titleTaken(tree, "folder", "In Folder"))
        assertFalse(WikiLogic.titleTaken(tree, null, ""))
    }

    @Test fun referenceWikisAreAMutedLastGroupEvenInAWorkSpace() {
        val ws = listOf(
            WikiInfo("personal:a", "k", title = "Kia", kind = "reference"), WikiInfo("personal:a", "s", kind = "server"),
            WikiInfo("ws_X", "r", kind = "reference", projectId = pr), WikiInfo("personal:a", "c", kind = "custom"),
        )
        val g = WikiLogic.groupWikis(ws)
        assertEquals(3, g.size)
        assertTrue(g[0] is WikiLogic.Group.Server)
        assertTrue(g[1] is WikiLogic.Group.Other)
        val ref = g[2] as WikiLogic.Group.Reference
        assertEquals(listOf("k", "r"), ref.wikis.map { it.slug })
        assertTrue(WikiLogic.isReference(ws[0]))
        assertFalse(WikiLogic.isReference(ws[1]))
    }

    /** THE case table shared with the web (`eri-brain-dashboard/tests/wiki-asset-url.test.mjs`, `ASSET_CASES`): change one, change the other. */
    private val assetCases = listOf(
        Triple("chap/sec/_index.md", "../../_assets/siyuan/a%201.jpeg", "siyuan/a 1.jpeg"),
        Triple("page.md", "_assets/x.png", "x.png"),
        Triple("guide/page.md", "../_assets/img/é%C3%A9.png", "img/éé.png"),
        Triple("guide/page.md", "./../_assets/a.png?raw=1#top", "a.png"),
        Triple("a/b/c.md", "../../_assets/p/q.png", "p/q.png"),
        Triple("page.md", "https://x.invalid/a.png", ""),
        Triple("page.md", "//x.invalid/a.png", ""),
        Triple("page.md", "/img/a.png", ""),
        Triple("page.md", "data:image/png;base64,AAAA", ""),
        Triple("chap/sec/_index.md", "../../../../x.png", ""),
        Triple("page.md", "pic.png", ""),
        Triple("guide/page.md", "../elsewhere/a.png", ""),
        Triple("page.md", "_assets/", ""),
        Triple("page.md", "_assets", ""),
    )

    @Test fun assetPathCases() {
        for ((path, url, want) in assetCases) assertEquals(want.ifEmpty { null }, WikiLogic.assetPath(path, url), "$path + $url")
    }

    @Test fun codeLanguagesStartWithPlainTextAndAreAllKnownToTheHighlighters() {
        assertEquals("", WikiLogic.CODE_LANGS.first())
        assertEquals(WikiLogic.CODE_LANGS.size, WikiLogic.CODE_LANGS.toSet().size)
        assertTrue("python" in WikiLogic.CODE_LANGS && "kotlin" in WikiLogic.CODE_LANGS)
    }
}
