// SPDX-License-Identifier: MPL-2.0
// :core:finance — ERI Finance (SPEC §905): the shared Kotlin core of the finance screens on Android and iOS. The contract models
// (SPEC §900, integrations/portfolio-tracker/contract/finance-read-v1), the read-only client of /v1/finance/view/*, a repository with the
// last good payload per screen, the screen state holders (Today, Portfolio, Budget) and a demo source with invented numbers.
// No UI here (the Compose screens come next, in :core:brainshell) and no platform code: the cache is an interface.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            // the on-device SQLite layer shared with Note/Task (SqlDb, DbSchema): the offline cache of the Finance app
            api(project(":core:store"))
            api(libs.kotlinx.serialization.json)
            implementation(libs.kotlinx.coroutines.core)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
        // The SQLite cache is tested on the real framework SQLite through Robolectric, like :core:store (test-only).
        getByName("androidUnitTest").dependencies {
            implementation(libs.robolectric)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.finance"
    testOptions.unitTests.isIncludeAndroidResources = true
}
