// :core:designsystem — the shared look of the apps: theme (colors, spacing,
// shapes), components (orb, cards, chips, charts) and Markdown rendering.
plugins {
    alias(libs.plugins.brain.android.library)
    alias(libs.plugins.compose.compiler)
}

android {
    namespace = "io.github.enricof64.eri.core.designsystem"
    buildFeatures { compose = true }
}

dependencies {
    // The (pure) Markdown parser lives in :core:model.
    api(project(":core:model"))

    api(platform(libs.compose.bom))
    api(libs.compose.ui)
    api(libs.compose.ui.graphics)
    api(libs.compose.foundation)
    api(libs.compose.material3)
    api(libs.compose.material.icons)
    // The voice orb pauses its frame loop when the screen is not visible.
    implementation(libs.androidx.lifecycle.runtime.compose)
    // BrainAppTheme keeps the system bar icons in step with the theme.
    implementation(libs.androidx.activity.compose)
    implementation(libs.compose.ui.tooling.preview)
}
