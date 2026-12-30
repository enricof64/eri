// SPDX-License-Identifier: MPL-2.0
// :app-archive — "ERI Archive": the Android file manager with ERI Files built in (docs/brain-assist/spec/1000-eri-archive-android.md).
// The home screen lists the device's storage volumes and the state of all-files access (with an explanation before the system page); it
// connects to an ERI Files server with the shared sign-in (:core:onboarding) or a pasted token (:core:files); one folder can be paired for sync.
// The remaining slices of the spec come later. Released like the other apps (dev pre-release first, `archive-vX.Y.Z`, APK `eri-archive-<versionName>.apk`: .github/android-apps.json, docs/operate/archive-obtainium.md).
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

/** This app's id (`.debug` is appended for debug builds). Distinct from ERI Files'. */
val archiveApplicationId = setting("brain.archive.applicationId", "BRAIN_ARCHIVE_APPLICATION_ID") ?: "io.github.enricof64.eri.archive"
/** Second Brain's id, to ask it for its profile (the signing-key share the other apps use); `.debug` is appended for debug builds. */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"
/** Server pre-filled in onboarding; empty = the user types it. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

/** Launcher name. */
val archiveAppName = setting("brain.archive.appName", "BRAIN_ARCHIVE_APP_NAME") ?: "ERI Archive"

android {
    namespace = "io.github.enricof64.eri.archive"

    defaultConfig {
        applicationId = archiveApplicationId
        resValue("string", "app_name", archiveAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
    }

    buildTypes {
        // a debug ERI Archive asks a debug ERI Brain, a release one a release one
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
    // the contract, the HTTP backend and the connection test of ERI Files; the shared sign-in; the theme
    implementation(project(":core:files"))
    // incoming files (copy to private storage, the policy that refuses our own provider) and the kept copies of pinned files
    implementation(project(":core:filesui"))
    implementation(project(":core:onboarding"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:network"))

    implementation(libs.kotlinx.coroutines.android)
    // the periodic sync pass (SyncWorker)
    implementation(libs.androidx.work.runtime.ktx)
    // the pass config and the status are JSON (its `api` comes through :core:files, named here because this module uses it directly)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.ktor.client.mock)
}
