// SPDX-License-Identifier: AGPL-3.0-only
// :core:today — the «Oggi» view of ERI Brain for iOS (SPEC §230): the day from `GET /v1/agenda/widget`, the
// state holder (load, refresh, optimistic task tick) and the Compose Multiplatform screen. The pure rules
// (what is still to come, the counts, the date) are tested on the JVM. Android's Today (SPEC 551) is in the `full`
// package (TodayFullScreen + TodayFullController, `GET /v1/today`); the cards under the day are shared with iOS.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            api(project(":core:designsystem"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(libs.cmp.icons.extended)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.today.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.today"
}
