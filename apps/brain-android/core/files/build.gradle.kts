// SPDX-License-Identifier: MPL-2.0
// :core:files — ERI Files app, step S0 (docs/dev/eri-files-app.md): the contract between the app and a file backend.
// Wire models of the ERI Files server (/v1/files, SPEC 991-994), the `FilesBackend` interface and its `Capabilities`,
// the error taxonomy, name rules, a repository with an offline-cache interface, the restart-safe upload-queue state
// machine and a `FakeBackend` with invented data. No UI, no HTTP client and no platform code yet (S1).
import org.jetbrains.kotlin.gradle.plugin.mpp.KotlinNativeTarget

plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    // The iOS test binaries of this module link the SQLite driver of :core:store (IosFilesDbTest): the system SQLite, in every iOS SDK.
    targets.withType<KotlinNativeTarget>().configureEach {
        binaries.configureEach { linkerOpts("-lsqlite3") }
    }
    sourceSets {
        commonMain.dependencies {
            api(project(":core:model"))
            // S1: the HTTP client of NativeBackend (ktor comes through :core:network) and the SQLite layer of the offline stores.
            api(project(":core:network"))
            api(project(":core:store"))
            api(libs.kotlinx.serialization.json)
            implementation(libs.kotlinx.coroutines.core)
        }
        // The SQLite stores run on the real framework SQLite through Robolectric (test only: nothing reaches the APKs).
        getByName("androidUnitTest").dependencies {
            implementation(libs.robolectric)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.files"
    testOptions.unitTests.isIncludeAndroidResources = true
}
