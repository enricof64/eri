// SPDX-License-Identifier: MPL-2.0
// :core:brainshell — the frame of ERI Brain on iOS (SPEC §230): the gate (no profile = onboarding), the three tabs
// (Oggi, ERI, Impostazioni), the settings and the router of `brain://` links. It sits in its own module with an
// Android target so that all of it compiles and its pure parts are tested on Linux; the iOS app (:app-ios-brain)
// only wires the platform in. Android's ERI Brain draws its Agenda from here (SPEC 550); the rest of its screens still have their own copy.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            api(project(":core:designsystem"))
            api(project(":core:today"))
            api(project(":core:kanban"))
            implementation(project(":core:finance"))
            api(project(":core:chatui"))
            api(project(":core:tasks"))
            api(project(":core:assist"))
            api(project(":core:onboarding"))
            implementation(project(":core:phone"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.datetime)
            // the scripted Work server of the dev fixture (SPEC 681.6); ships in the framework like the chat's FixtureChatBackend
            implementation(libs.ktor.client.mock)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(libs.androidx.lifecycle.viewmodel)
            implementation(libs.cmp.icons.extended)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.brainshell.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.brainshell"
}
