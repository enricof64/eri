// SPDX-License-Identifier: MPL-2.0
// :app-ios-files — the iOS app of ERI Files as a Kotlin framework. The contract, the HTTP backend and the offline stores are
// :core:files, the screens are :core:filesui (shared with Android); this module only wires them to the iOS platform (profile
// storage, Keychain, the SQLite file, PDFKit and Quick Look through the host in :core:filesui, the debug launch seam) and exports
// the framework embedded by the Xcode project in apps/brain-ios. iOS targets only: on Linux (CI) nothing is built here.
plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    listOf(iosArm64(), iosSimulatorArm64()).forEach { target ->
        target.binaries.framework {
            baseName = "ERIFilesShared"
            isStatic = true
            // The system SQLite the store's driver binds to: a static framework does not carry :core:store's linker option.
            linkerOpts("-lsqlite3")
        }
    }
    sourceSets {
        commonMain.dependencies {
            implementation(project(":core:files"))
            implementation(project(":core:filesui"))
            implementation(project(":core:onboarding"))
            implementation(project(":core:designsystem"))
            implementation(project(":core:network"))
            implementation(project(":core:store"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
        }
    }
}
