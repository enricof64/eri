// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The pure logic, ported from `mem0-dashboard/tests/wikipage-model.test.mjs`. */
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
}
