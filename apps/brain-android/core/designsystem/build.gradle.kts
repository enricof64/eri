// SPDX-License-Identifier: MPL-2.0
// :core:designsystem — the shared look of the apps: theme (colors, spacing,
// shapes), components (orb, cards, chips, charts) and Markdown rendering.
// Compose Multiplatform (SPEC §204): the look lives in commonMain and runs on Android and iOS;
// what needs the platform (edge-to-edge bars, file downloads, bitmaps, back button, font files) is in androidMain/iosMain.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            // The (pure) Markdown parser lives in :core:model.
            api(project(":core:model"))
            api(compose.runtime)
            api(compose.ui)
            api(compose.foundation)
            api(compose.material3)
            api(libs.cmp.icons.extended)
            implementation(compose.components.uiToolingPreview)
            // rememberResumeCount (refresh on return to the foreground), Android and iOS alike.
            implementation(libs.androidx.lifecycle.runtime.compose)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
        }
        androidMain.dependencies {
            // BrainAppTheme keeps the system bar icons in step with the theme.
            implementation(libs.androidx.activity.compose)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.designsystem"
}
