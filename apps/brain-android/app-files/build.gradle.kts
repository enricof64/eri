// SPDX-License-Identifier: MPL-2.0
// :app-files — "ERI Files": the Android app of ERI Files (docs/dev/eri-files-app.md). A shell for now: the theme and a
// placeholder; the screens (:core:filesui) and the WorkManager driver come with the next steps. The contract, the HTTP
// backend and the offline stores live in :core:files.
//
// SDK levels, versioning, signing and R8: `brain.android.application` (build-logic/), the same as the other apps.
plugins {
    alias(libs.plugins.brain.android.application)
    alias(libs.plugins.compose.compiler)
}

// Everything deployment-specific is a Gradle property or an environment variable; nothing personal is baked into the code.
fun setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }

/** This app's id (`.debug` is appended for debug builds). */
val filesApplicationId = setting("brain.files.applicationId", "BRAIN_FILES_APPLICATION_ID") ?: "io.github.enricof64.eri.files"
/** Launcher name. */
val filesAppName = setting("brain.files.appName", "BRAIN_FILES_APP_NAME") ?: "ERI Files"

android {
    namespace = "io.github.enricof64.eri.files"

    defaultConfig {
        applicationId = filesApplicationId
        resValue("string", "app_name", filesAppName)
    }

    buildFeatures {
        compose = true
    }

    testOptions.unitTests.isIncludeAndroidResources = true

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
    }
}

dependencies {
    implementation(project(":core:files"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:network"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.compose.bom))
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
}
