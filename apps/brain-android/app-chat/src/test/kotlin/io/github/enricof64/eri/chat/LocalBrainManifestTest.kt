// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * The local brain is lent only to apps signed with our key (SPEC §16.9): the
 * permission is `signature`, the service is guarded by it, and ERI Chat asks
 * for it. Read from the manifests themselves, so a careless edit fails here.
 */
class LocalBrainManifestTest {
    private val android = "http://schemas.android.com/apk/res/android"
    private fun doc(path: String) = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }
        .newDocumentBuilder().parse(File(path))

    private fun elements(path: String, tag: String) = doc(path).getElementsByTagName(tag).let { l -> (0 until l.length).map { l.item(it) as org.w3c.dom.Element } }

    @Test fun thePermissionIsSignatureOnly() {
        val p = elements("../core/onboarding/src/androidMain/AndroidManifest.xml", "permission")
            .single { it.getAttributeNS(android, "name") == "\${brainLocalBrainPermission}" }
        assertEquals("signature", p.getAttributeNS(android, "protectionLevel"))
        assertTrue(elements("../core/onboarding/src/androidMain/AndroidManifest.xml", "uses-permission")
            .any { it.getAttributeNS(android, "name") == "\${brainLocalBrainPermission}" }, "every app of the family requests it")
    }

    @Test fun theServiceIsGuardedByIt() {
        val s = elements("../androidApp/src/main/AndroidManifest.xml", "service")
            .single { it.getAttributeNS(android, "name") == ".localbrain.LocalBrainService" }
        assertEquals("\${brainLocalBrainPermission}", s.getAttributeNS(android, "permission"))
        assertEquals("true", s.getAttributeNS(android, "exported"))
    }
}
