// SPDX-License-Identifier: MPL-2.0
// :core:sync — what ERI Note and ERI Task's sync share. `SyncLoop` (debounce, reachability, status) is
// common code (Android + iOS, SPEC §228); the WorkManager part (sync with the app closed) is Android only.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            // the pocket pack (SPEC 898): its on-device store reuses the SQLite layer shared with Note/Task
            api(project(":core:store"))
            api(libs.kotlinx.serialization.json)
            implementation(libs.kotlinx.coroutines.core)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
        getByName("androidUnitTest").dependencies {
            implementation(libs.robolectric)
        }
        androidMain.dependencies {
            api(libs.androidx.work.runtime.ktx)
            implementation(libs.kotlinx.coroutines.android)
        }
    }
}

kotlin {
    // The iOS test binaries link the SQLite driver of :core:store: the system SQLite, in every iOS SDK.
    targets.withType<org.jetbrains.kotlin.gradle.plugin.mpp.KotlinNativeTarget>().configureEach {
        binaries.configureEach { linkerOpts("-lsqlite3") }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.sync"
    testOptions.unitTests.isIncludeAndroidResources = true
}
