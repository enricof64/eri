// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.shared.history.CodeFiles.Preview
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// SPEC §147: the pure rules of the file browser. Fictional data only.
class CodeFilesTest {
    @Test fun sourcesOnlyForIdsTheRoutesAccept() {
        assertEquals("pr_01JAAAAAAAAAAAAAAAAAAAAAA1", CodeFiles.project("pr_01JAAAAAAAAAAAAAAAAAAAAAA1")?.id)
        assertNull(CodeFiles.project("../x"))
        assertNull(CodeFiles.session("../x"))
        assertNull(CodeFiles.session("c0ffee00", space = "personal:alice")?.space)
        assertEquals("ws_01JABCDEFGHJKMNPQRSTVWXYZ0", CodeFiles.session("c0ffee00", "ws_01JABCDEFGHJKMNPQRSTVWXYZ0")?.space)
    }

    @Test fun pathsAndBreadcrumb() {
        assertEquals("a/b", CodeFiles.normRel("/a//./b/"))
        assertEquals("", CodeFiles.normRel("a/../b"))
        assertEquals("", CodeFiles.normRel("a\u0000b"))
        assertEquals("a/b", CodeFiles.parent("a/b/c"))
        assertEquals("", CodeFiles.parent("a"))
        assertEquals(listOf("acme" to "", "app" to "app", "src" to "app/src"), CodeFiles.crumbs("app/src", "acme"))
    }

    @Test fun entriesSortedAndPreviews() {
        val e = { n: String, k: String -> CodeFileEntry(name = n, path = n, kind = k, size = 10) }
        val s = CodeFiles.sorted(listOf(e("b.txt", "file"), e("Build", "dir"), e("a", "dir"), CodeFileEntry(name = "x", path = "../x")))
        assertEquals(listOf("a", "Build", "b.txt"), s.map { it.name })
        assertEquals(Preview.LOCKED, CodeFiles.preview(e(".env", "file").copy(locked = true)))
        assertEquals(Preview.LARGE, CodeFiles.preview(e("big.log", "file").copy(size = CodeFiles.PREVIEW_MAX + 1)))
        assertEquals(Preview.IMAGE, CodeFiles.preview(e("a.png", "file").copy(mime = "image/png")))
        assertEquals(Preview.TEXT, CodeFiles.preview(e("x.svg", "file").copy(mime = "image/svg+xml")))
        assertEquals(Preview.MARKDOWN, CodeFiles.preview(e("README.md", "file")))
        assertEquals(Preview.NONE, CodeFiles.preview(e("src", "dir")))
        assertEquals("app-release.apk", CodeFiles.safeName("out/app-release.apk"))
        assertEquals("file", CodeFiles.safeName("../.."))
        assertEquals("1.5 MB", CodeFiles.size(1572864))
    }

    @Test fun listDecodesAndSaysWhenAProjectHasNoFolder() {
        val l = BrainJson.decodeFromString(CodeFileList.serializer(),
            """{"project":{"id":"p","name":"Acme"},"folders":[],"folder":null,"path":"","entries":[],"truncated":false}""")
        assertTrue(l.noFolder)
        val s = BrainJson.decodeFromString(CodeFileList.serializer(), """{"path":"","entries":[{"name":"a","path":"a","kind":"dir"}]}""")
        assertFalse(s.noFolder)
        assertTrue(s.entries[0].isDir)
    }
}
