// SPDX-License-Identifier: MPL-2.0
// :core:mailui — the screens of ERI Mail (docs/dev/eri-mail-app.md): the gate (app lock, sign-in or demo), the unified inbox, the
// conversation, search and settings, in Compose Multiplatform over :core:mail (the contract, the encrypted cache, the outbox) and
// :core:designsystem. Strings are Compose Resources (en + it). Platform pieces (BiometricPrompt / LocalAuthentication, the SQLite file,
// FLAG_SECURE) are the host's: it hands them in through `MailAppEnv`. Like :core:financeui it does NOT depend on :core:brainshell.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:mail"))
            api(project(":core:network"))
            api(project(":core:designsystem"))
            api(project(":core:onboarding"))
            implementation(libs.kotlinx.coroutines.core)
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
            implementation(libs.ktor.client.mock)
        }
        getByName("androidUnitTest").dependencies {
            implementation(libs.robolectric)
            implementation(libs.ktor.client.mock)
            // The compose test library has no version of its own: the BOM of the other apps gives it.
            implementation(project.dependencies.platform(libs.compose.bom))
            implementation(libs.compose.ui.test.junit4)
            implementation("androidx.compose.ui:ui-test-manifest")
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.mailui.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.mailui"
    // :core:onboarding's manifest names two permissions by placeholder (the application plugin fills them); the unit-test manifest of this library needs a value
    defaultConfig {
        manifestPlaceholders["brainSharePermission"] = "io.github.enricof64.eri.mailui.test.SHARE"
        manifestPlaceholders["brainLocalBrainPermission"] = "io.github.enricof64.eri.mailui.test.LOCAL_BRAIN"
    }
    testOptions.unitTests.isIncludeAndroidResources = true
}
