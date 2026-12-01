// SPDX-License-Identifier: AGPL-3.0-only
// :core:sync — what ERI Note and ERI Task's sync share. `SyncLoop` (debounce, reachability, status) is
// common code (Android + iOS, SPEC §228); the WorkManager part (sync with the app closed) is Android only.
plugins {
    alias(libs.plugins.brain.kmp.library)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            implementation(libs.kotlinx.coroutines.core)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
        androidMain.dependencies {
            api(libs.androidx.work.runtime.ktx)
            implementation(libs.kotlinx.coroutines.android)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.sync"
}
