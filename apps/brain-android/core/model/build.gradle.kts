// SPDX-License-Identifier: MPL-2.0
// :core:model — contract models (REST §1.2, WS §1.3), lenient JSON, pure
// parsers (Markdown, Today) and storage interfaces. No networking.
// Packages are `io.github.enricof64.eri.shared.*` (the name predates the module
// split): moving files between modules did not change a line of code.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(libs.kotlinx.serialization.json)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.model"
}
