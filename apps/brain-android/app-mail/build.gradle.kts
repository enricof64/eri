// SPDX-License-Identifier: MPL-2.0
// :app-mail — "ERI Mail": the Android host of the phone mail app (docs/dev/eri-mail-app.md). The screens, the demo and the gate are
// :core:mailui, the HTTP client, the encrypted cache, the outbox and the controllers are :core:mail; this module only wires the platform:
// the profile store (Keystore), the sealed SQLite cache kept out of backups, the BiometricPrompt lock, FLAG_SECURE, the back button and
// the network signal that sends the outbox. Released like the other apps (dev pre-release first,
// `mail-vX.Y.Z`, APK `eri-mail-<versionName>.apk`: .github/android-apps.json, docs/guide/obtainium.md).
//
// SDK levels, versioning, signing and R8: `brain.android.application` (build-logic/), the same as the other apps of the family.
plugins {
    alias(libs.plugins.brain.android.application)
    alias(libs.plugins.compose.compiler)
}

// Everything deployment-specific is a Gradle property or an environment variable; nothing personal is baked into the code.
fun setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }

/** This app's id (`.debug` is appended for debug builds). */
val mailApplicationId = setting("brain.mail.applicationId", "BRAIN_MAIL_APPLICATION_ID") ?: "io.github.enricof64.eri.mail"
/** Launcher name. */
val mailAppName = setting("brain.mail.appName", "BRAIN_MAIL_APP_NAME") ?: "ERI Mail"
/** ERI Brain's id, to ask it for its profile (the signing-key share the other apps use); `.debug` is appended for debug builds. */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.mail.app"

    defaultConfig {
        applicationId = mailApplicationId
        resValue("string", "app_name", mailAppName)
    }

    buildTypes {
        // a debug app asks a debug ERI Brain, a release one a release one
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
    }

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
    }
}

dependencies {
    implementation(project(":core:mailui"))
    implementation(project(":core:mail"))
    implementation(project(":core:onboarding"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:network"))
    // the «new mail» alert: the shared UnifiedPush registration (:core:push) and the periodic check (WorkManager)
    implementation(project(":core:push"))
    implementation(libs.androidx.work.runtime.ktx)
    // SQLite shared with Note and Task: the offline cache
    implementation(project(":core:store"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    // BiometricPrompt (biometrics with the device credential as the fallback): the app lock
    implementation(libs.androidx.biometric)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.robolectric)
    testImplementation(libs.ktor.client.mock)
    // Reference screenshots (see src/test/.../shots): only written when MAIL_SHOTS_DIR is set.
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
}

android.testOptions.unitTests.isIncludeAndroidResources = true
