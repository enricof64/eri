// SPDX-License-Identifier: MPL-2.0
// :core:financeui — ERI Finance app (docs/dev/eri-finance-app.md): the standalone screens shared by Android (:app-finance) and iOS
// (:app-ios-finance), in Compose Multiplatform. The gate (no profile = the shared onboarding with a «Try the demo» path), Home (net worth,
// accounts, personal/family switch), the account detail with its transactions, the Family view (totals only) and the empty / error /
// offline states. The state holders and the HTTP client are :core:finance; this module only draws them. It does NOT depend on
// :core:brainshell (that would drag chat, assist and tasks into a finance-only app): the older Finance section of ERI Brain keeps its own screens.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:finance"))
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
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.financeui.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.financeui"
}
