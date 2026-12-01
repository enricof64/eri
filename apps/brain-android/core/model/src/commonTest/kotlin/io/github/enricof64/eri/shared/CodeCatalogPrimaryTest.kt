// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

// SPEC §55: the work catalog sends `primary` as an object; the bare URL of older builds still reads.
class CodeCatalogPrimaryTest {
    private fun catalog(primary: String) = BrainJson.decodeFromString(CodeCatalog.serializer(), """
        {"projects":[{"path":"acme-web","git":true,"project_id":"pr_1",
          "project":{"id":"pr_1","name":"Acme Web","slug":"acme-web","primary":$primary}}],
         "space_projects":[{"id":"pr_1","name":"Acme Web","slug":"acme-web","primary":$primary,"local":true,"clone":true}],
         "connections":[]}""")

    @Test fun primaryAsObject() {
        val c = catalog("""{"url":"https://forge.example/acme/web","provider":"github","owner":"acme","repo":"web","confirmed":true}""")
        assertEquals("https://forge.example/acme/web", c.projects.single().project?.primary)
        assertEquals("https://forge.example/acme/web", c.spaceProjects.single().primary)
    }

    @Test fun primaryAsString() {
        val c = catalog("\"https://forge.example/acme/web\"")
        assertEquals("https://forge.example/acme/web", c.projects.single().project?.primary)
    }

    @Test fun primaryNull() {
        assertNull(catalog("null").spaceProjects.single().primary)
    }
}
