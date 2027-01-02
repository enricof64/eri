// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Compose Multiplatform resources do not de-escape `%%`: a string written `%1$d%%` (the Android way) shows TWO percent signs
 * (and a screen reader reads both). In a composeResources folder write the word ("percent") or a single `%`.
 */
class ComposeStringsGuardTest {
    @Test fun noComposeResourceUsesADoublePercent() {
        val root = generateSequence(File("").absoluteFile) { it.parentFile }.firstOrNull { File(it, "settings.gradle.kts").exists() }
        assertTrue(root != null, "the brain-android root was not found from ${File("").absolutePath}")
        val bad = root.walkTopDown().onEnter { it.name != "build" && it.name != ".gradle" }
            .filter { it.extension == "xml" && "composeResources" in it.path.replace('\\', '/') }
            .flatMap { f -> f.readLines().withIndex().filter { "%%" in it.value }.map { "${f.relativeTo(root)}:${it.index + 1}" } }.toList()
        assertTrue(bad.isEmpty(), "a literal %% in a Compose resource is shown twice: $bad")
    }
}

class RetryReasonTest {
    @Test fun aReasonThatIsRetriedByItselfHasNoTryAgainLaterOfItsOwn() {
        assertTrue(retryReasonResource("no_space") != errorTextResource(io.github.enricof64.eri.files.FilesError.Other("no_space", 0)))
        assertTrue(retryReasonResource("busy") != errorTextResource(io.github.enricof64.eri.files.FilesError.Other("busy", 0)))
    }
}
