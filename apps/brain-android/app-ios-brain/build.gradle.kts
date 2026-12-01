// SPDX-License-Identifier: AGPL-3.0-only
// :app-ios-brain — the iOS app of ERI Brain as a Kotlin framework (SPEC §230). The UI is :core:brainshell (shared, compiled and
// tested on Android's JVM); this module only wires it to iOS (Keychain, UserDefaults, the `brain://` link entry, the debug
// launch seam) and exports the framework the Xcode project in apps/brain-ios embeds. iOS targets only: on Linux nothing is built here.
plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    listOf(iosArm64(), iosSimulatorArm64()).forEach { target ->
        target.binaries.framework {
            baseName = "ERIBrainShared"
            isStatic = true
        }
    }
    sourceSets {
        commonMain.dependencies {
            implementation(project(":core:brainshell"))
            implementation(project(":core:chatui"))
            implementation(project(":core:assist"))
            implementation(project(":core:designsystem"))
            implementation(project(":core:network"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
        }
    }
}
