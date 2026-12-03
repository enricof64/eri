// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Security audit "Vertical 7" (2026-12-02), regression guards read from the
 * sources themselves: no signing key in the tree, the local brain off in debug
 * builds, nothing app-private in device transfers.
 */
class ClientSecurityTest {
    private val android = "http://schemas.android.com/apk/res/android"
    private val root = File("..") // apps/brain-android (the test runs in app-chat/)

    @Test fun noKeystoreIsCommittedOrReferencedAsFallback() {
        val skip = setOf("build", ".gradle", ".git", ".kotlin", "node_modules")
        val found = root.walkTopDown().onEnter { it.name !in skip }
            .filter { it.isFile && (it.extension in setOf("keystore", "jks", "p12", "pfx") || it.name == "debug.keystore") }
            .map { it.relativeTo(root).path }.toList()
        assertEquals(emptyList(), found, "a signing key is in the tree: the old debug key was public, never commit one")
        val plugin = File(root, "build-logic/convention/src/main/kotlin/AndroidApplicationConventionPlugin.kt").readText()
        assertFalse(plugin.contains("rootProject.file(\"keystore"), "the plugin must not fall back to a committed keystore")
    }

    @Test fun localBrainServiceIsDisabledInDebugBuilds() {
        val plugin = File(root, "build-logic/convention/src/main/kotlin/AndroidApplicationConventionPlugin.kt").readText()
        assertTrue(Regex("""getByName\("debug"\)[\s\S]*?brainLocalBrainEnabled"\]\s*=\s*\(setting\("brain\.debug\.localBrain""").containsMatchIn(plugin))
        assertTrue(plugin.contains("manifestPlaceholders[\"brainLocalBrainEnabled\"] = \"true\""), "release keeps it enabled")
        val doc = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }.newDocumentBuilder()
            .parse(File(root, "androidApp/src/main/AndroidManifest.xml"))
        val services = doc.getElementsByTagName("service")
        val s = (0 until services.length).map { services.item(it) as org.w3c.dom.Element }
            .single { it.getAttributeNS(android, "name") == ".localbrain.LocalBrainService" }
        assertEquals("\${brainLocalBrainEnabled}", s.getAttributeNS(android, "enabled"))
    }

    @Test fun everyAppExcludesAllPrivateDomainsFromBackupAndTransfer() {
        val files = root.listFiles().orEmpty().map { File(it, "src/main/res/xml/data_extraction_rules.xml") }.filter { it.isFile }
        assertTrue(files.size >= 6, "found ${files.size} data_extraction_rules.xml")
        for (f in files) {
            val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(f)
            for (section in listOf("cloud-backup", "device-transfer")) {
                val sec = doc.getElementsByTagName(section).item(0) as org.w3c.dom.Element
                val ex = sec.getElementsByTagName("exclude")
                val domains = (0 until ex.length).map { (ex.item(it) as org.w3c.dom.Element).getAttribute("domain") }.toSet()
                assertTrue(domains.containsAll(setOf("sharedpref", "database", "file", "root")), "${f.path} $section excludes $domains")
            }
        }
    }
}
