// SPDX-License-Identifier: AGPL-3.0-only
// :core:onboarding — adding a profile (server + token, typed or from a QR), readable error
// messages, OIDC sign-in and the account screens, shared by every app.
// Compose Multiplatform (SPEC §209): screens, view models and logic are in commonMain and run on
// Android and iOS; what needs the platform (QR scanner, browser sign-in, toasts, clipboard,
// profile sharing between apps, biometrics, WebView maps) is in androidMain/iosMain.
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
            // `Res` (strings) is public: the apps read a few of the module's strings.
            api(compose.components.resources)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(libs.androidx.lifecycle.viewmodel)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
        }
        androidMain.dependencies {
            implementation(libs.kotlinx.coroutines.android)
            implementation(libs.androidx.core.ktx)
            implementation(libs.androidx.activity.compose)
            api(libs.androidx.lifecycle.viewmodel.compose)
            // Profile QR scanning (ZXing, Apache-2.0, no ML Kit/GMS).
            implementation(libs.zxing.android.embedded)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.core.onboarding.generated.resources"
    publicResClass = true
}

android {
    namespace = "io.github.enricof64.eri.core.onboarding"
}
