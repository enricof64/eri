// SPDX-License-Identifier: AGPL-3.0-only
// :app-ios-chat — the iOS app of ERI Chat as a Kotlin framework (SPEC §207, §212). The Compose UI is :core:chatui (shared with
// Android); this module only wires it to the iOS platform (profile storage, Keychain, the debug launch seam) and exports the
// framework embedded by the Xcode project in apps/brain-ios. iOS targets only: on Linux (CI) nothing is built here.
plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    listOf(iosArm64(), iosSimulatorArm64()).forEach { target ->
        target.binaries.framework {
            baseName = "ERIChatShared"
            isStatic = true
        }
    }
    sourceSets {
        commonMain.dependencies {
            implementation(project(":core:assist"))
            implementation(project(":core:chatui"))
            implementation(project(":core:designsystem"))
            implementation(project(":core:network"))
            implementation(project(":core:onboarding"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.serialization.json)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
        }
    }
}
