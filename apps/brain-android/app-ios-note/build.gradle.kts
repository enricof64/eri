// SPDX-License-Identifier: MPL-2.0
// :app-ios-note — the iOS app of ERI Note as a Kotlin framework (SPEC §228). The engine and the screens are :core:notes
// (shared with Android); this module only wires them to the iOS platform (profile storage, Keychain, the SQLite file, the
// debug launch seam) and exports the framework embedded by the Xcode project in apps/brain-ios. iOS targets only: on Linux
// (CI) nothing is built here.
plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    listOf(iosArm64(), iosSimulatorArm64()).forEach { target ->
        target.binaries.framework {
            baseName = "ERINoteShared"
            isStatic = true
            // The system SQLite the store's driver binds to: a static framework does not carry :core:store's linker option.
            linkerOpts("-lsqlite3")
        }
    }
    sourceSets {
        commonMain.dependencies {
            implementation(project(":core:notes"))
            implementation(project(":core:onboarding"))
            implementation(project(":core:designsystem"))
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(project(":core:network"))
            implementation(project(":core:store"))
            implementation(project(":core:sync"))
            implementation(project(":core:wiki"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
        }
    }
}
