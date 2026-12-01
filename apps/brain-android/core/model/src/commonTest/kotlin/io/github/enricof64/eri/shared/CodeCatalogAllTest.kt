// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.CodeCatalogAll
import io.github.enricof64.eri.shared.history.CodeFolderRow
import io.github.enricof64.eri.shared.history.CodeLastCommit
import io.github.enricof64.eri.shared.history.CodeSpaceRef
import io.github.enricof64.eri.shared.history.CodeUnifiedProject
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

// Unified catalog for the new-session picker (SPEC §28.2).
class CodeCatalogAllTest {
    @Test fun catalogAllWithProjectsAndUnlinked() {
        val json = """
            {"projects":[
              {"id":"pr_acme","name":"Acme Web","slug":"acme-web",
               "primary":"https://forge.example/acme/web",
               "space":{"id":"w_team","name":"Team","kind":"work"},
               "code_paths":["acme-web","acme-web-lib"],
               "folders":[
                 {"path":"acme-web","branch":"main","dirty":false,"git":true,"kind":"repo",
                  "last_commit":{"sha":"abc1234","subject":"Add feature X","date":"2026-10-25T10:30:00Z"}},
                 {"path":"acme-web-lib","branch":"develop","dirty":true,"git":true,"kind":"worktree",
                  "last_commit":{"sha":"def5678","subject":"Fix bug Y","date":"2026-10-24T15:00:00Z"}}
               ]
              }
            ],
             "unlinked":[
              {"path":"scratch","branch":null,"dirty":false,"git":false,"kind":"folder",
               "last_commit":null}
            ],
             "spaces":[
              {"id":"w_team","name":"Team","kind":"work"},
              {"id":"personal:alice","name":"Personal","kind":"personal"}
            ]
            }
        """.trimIndent()
        val catalog = BrainJson.decodeFromString(CodeCatalogAll.serializer(), json)

        assertEquals(1, catalog.projects.size)
        val proj = catalog.projects.single()
        assertEquals("pr_acme", proj.id)
        assertEquals("Acme Web", proj.name)
        assertEquals("acme-web", proj.slug)
        assertEquals("https://forge.example/acme/web", proj.primary)
        assertEquals("w_team", proj.space?.id)
        assertEquals("Team", proj.space?.name)
        assertEquals("work", proj.space?.kind)
        assertEquals(listOf("acme-web", "acme-web-lib"), proj.codePaths)
        assertEquals(2, proj.folders.size)

        val folder1 = proj.folders[0]
        assertEquals("acme-web", folder1.path)
        assertEquals("main", folder1.branch)
        assertEquals(false, folder1.dirty)
        assertEquals(true, folder1.git)
        assertEquals("repo", folder1.kind)
        assertEquals("abc1234", folder1.lastCommit?.sha)
        assertEquals("Add feature X", folder1.lastCommit?.subject)
        assertEquals("2026-10-25T10:30:00Z", folder1.lastCommit?.date)

        assertEquals(1, catalog.unlinked.size)
        val unlinked = catalog.unlinked.single()
        assertEquals("scratch", unlinked.path)
        assertNull(unlinked.branch)
        assertEquals(false, unlinked.dirty)
        assertEquals(false, unlinked.git)
        assertEquals("folder", unlinked.kind)
        assertNull(unlinked.lastCommit)

        assertEquals(2, catalog.spaces.size)
        assertEquals("w_team", catalog.spaces[0].id)
        assertEquals("Team", catalog.spaces[0].name)
        assertEquals("work", catalog.spaces[0].kind)
    }

    @Test fun catalogAllMinimal() {
        val json = """{"projects":[],"unlinked":[],"spaces":[]}"""
        val catalog = BrainJson.decodeFromString(CodeCatalogAll.serializer(), json)
        assertEquals(0, catalog.projects.size)
        assertEquals(0, catalog.unlinked.size)
        assertEquals(0, catalog.spaces.size)
    }
}
