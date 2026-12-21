// SPDX-License-Identifier: MPL-2.0
// :core:files — ERI Files app, step S0 (docs/dev/eri-files-app.md): the contract between the app and a file backend.
// Wire models of the ERI Files server (/v1/files, SPEC 991-994), the `FilesBackend` interface and its `Capabilities`,
// the error taxonomy, name rules, a repository with an offline-cache interface, the restart-safe upload-queue state
// machine and a `FakeBackend` with invented data. No UI, no HTTP client and no platform code yet (S1).
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:model"))
            api(libs.kotlinx.serialization.json)
            implementation(libs.kotlinx.coroutines.core)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.files"
}
