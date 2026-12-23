// SPDX-License-Identifier: MPL-2.0
// :app-ios-finance — the iOS app of ERI Finance as a Kotlin framework (docs/dev/eri-finance-app.md). The screens and the demo are
// :core:financeui (shared with Android); this module only wires them to the iOS platform (profile storage, Keychain, the SQLite
// cache kept out of backups, the debug launch seam) and exports the framework embedded by the Xcode project in apps/brain-ios.
// iOS targets only: on Linux (CI) the klib is compiled, nothing is linked here.
plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    listOf(iosArm64(), iosSimulatorArm64()).forEach { target ->
        target.binaries.framework {
            baseName = "ERIFinanceShared"
            isStatic = true
            // The system SQLite the store's driver binds to: a static framework does not carry :core:store's linker option.
            linkerOpts("-lsqlite3")
        }
    }
    sourceSets {
        commonMain.dependencies {
            implementation(project(":core:financeui"))
            implementation(project(":core:finance"))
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
