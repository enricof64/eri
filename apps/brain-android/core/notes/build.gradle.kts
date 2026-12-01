// SPDX-License-Identifier: AGPL-3.0-only
// :core:notes — the notes engine of ERI Note, shared by Android and iOS (SPEC §228): the store contract and
// its SQLite implementation (on :core:store), the sync engine against the server's notes API, the formatting
// model (NoteDoc, Checklists) and the block editor. The Android app (:app-notes) and the iOS app
// (:app-ios-note) are screens on top of it.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            api(project(":core:store"))
            api(project(":core:sync"))
            api(project(":core:designsystem"))
            api(project(":core:wiki"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.datetime)
            implementation(libs.androidx.lifecycle.viewmodel)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
            implementation(libs.cmp.icons.extended)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
        androidMain.dependencies {
            implementation(libs.kotlinx.coroutines.android)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.notes.resources"
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.notes"
}
