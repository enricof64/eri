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
/** Second Brain's id, to ask it for its profile (the signing-key share the other apps use); `.debug` is appended for debug builds. */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"
/** Server pre-filled in onboarding; empty = the user types it. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

/** Launcher name. */
val filesAppName = setting("brain.files.appName", "BRAIN_FILES_APP_NAME") ?: "ERI Files"

android {
    namespace = "io.github.enricof64.eri.files"

    defaultConfig {
        applicationId = filesApplicationId
        // The document scanner's OpenCV (:core:scanengine) ships native libraries for four ABIs: keep the one real phones use.
        // Emulators on x86_64 get no OpenCV and fall back to the pure-Kotlin detector (docs/dev/eri-files-scanner.md).
        ndk { abiFilters += "arm64-v8a" }
        resValue("string", "app_name", filesAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
    }

    buildTypes {
        // a debug ERI Files asks a debug ERI Brain, a release one a release one
        getByName("debug") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted("$secondBrainApplicationId.debug"))
            manifestPlaceholders["secondBrainPackage"] = "$secondBrainApplicationId.debug"
        }
        getByName("release") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted(secondBrainApplicationId))
            manifestPlaceholders["secondBrainPackage"] = secondBrainApplicationId
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    testOptions.unitTests.isIncludeAndroidResources = true

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
    }
}

dependencies {
    implementation(project(":core:files"))
    implementation(project(":core:filesui"))
    implementation(project(":core:onboarding"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:network"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    // the upload worker: uploads go on with the app closed
    implementation(libs.androidx.work.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.compose.bom))
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
}

// Robolectric needs the merged resources and manifest (Android reference screenshots, src/testDebug/.../parity).
apply(from = "../gradle/parity.gradle.kts")
// the only tests of this module are the reference screenshots, which a normal run excludes: that is not a misconfiguration
tasks.withType<Test>().configureEach { failOnNoDiscoveredTests = false }

dependencies {
    // Reference screenshots on the JVM (see src/testDebug/.../parity); only run by ./gradlew :app-files:recordParityShots.
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
}
