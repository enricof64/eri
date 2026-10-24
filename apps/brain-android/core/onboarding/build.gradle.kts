// :core:onboarding — adding a profile (server + token, typed or from a QR) and
// readable error messages, shared by every app.
plugins {
    alias(libs.plugins.brain.android.library)
    alias(libs.plugins.compose.compiler)
}

android {
    namespace = "io.github.enricof64.eri.core.onboarding"
    buildFeatures { compose = true }
}

dependencies {
    api(project(":core:network"))
    api(project(":core:designsystem"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    api(libs.androidx.lifecycle.viewmodel.compose)
    // Profile QR scanning (ZXing, Apache-2.0, no ML Kit/GMS).
    implementation(libs.zxing.android.embedded)
}

dependencies {
    testImplementation(kotlin("test"))
}
