// SPDX-License-Identifier: MPL-2.0
// :core:phone — what ERI Phone (:app-phone) has that does not depend on Android: the strings (Compose Resources, en + it)
// and, from the next steps, the call/contact model, the T9 search, the recents grouping and the screens' view model (SPEC §540).
// The phone-only parts (InCallService, call log, recording, number blocking) stay in :app-phone: iOS has no counterpart.
// No iOS app consumes this module yet; the iOS targets come from the convention plugin and are not compiled on Linux.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:model"))
            api(project(":core:designsystem"))
            api(project(":core:network"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.serialization.json)
            api(libs.kotlinx.datetime)
            implementation(libs.androidx.lifecycle.viewmodel)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
        androidMain.dependencies {
            implementation(libs.kotlinx.coroutines.android)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.phone.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.phone"
}
