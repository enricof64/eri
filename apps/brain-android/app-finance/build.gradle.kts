// SPDX-License-Identifier: MPL-2.0
// :app-finance — "ERI Finance": the Android host of the finance app (docs/dev/eri-finance-app.md). The screens, the demo and the gate are
// :core:financeui, the HTTP client, the state holders and the cache schema are :core:finance; this module only wires the platform:
// the profile store (Keystore), the SQLite cache kept out of backups, FLAG_SECURE, the back button. Released like the other apps (dev pre-release first,
// `finance-vX.Y.Z`, APK `eri-finance-<versionName>.apk`: .github/android-apps.json, docs/guide/obtainium.md).
//
// SDK levels, versioning, signing and R8: `brain.android.application` (build-logic/), the same as the other apps of the family.
plugins {
    alias(libs.plugins.brain.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

// Everything deployment-specific is a Gradle property or an environment variable; nothing personal is baked into the code.
fun setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }

/** This app's id (`.debug` is appended for debug builds). */
val financeApplicationId = setting("brain.finance.applicationId", "BRAIN_FINANCE_APPLICATION_ID") ?: "io.github.enricof64.eri.finance"
/** Launcher name. */
val financeAppName = setting("brain.finance.appName", "BRAIN_FINANCE_APP_NAME") ?: "ERI Finance"
/** Server pre-filled in onboarding; empty = the user types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""

/** ERI Brain's id, to ask it for its profile (the signing-key share the other apps use); `.debug` is appended for debug builds. */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.finance.app"

    defaultConfig {
        applicationId = financeApplicationId
        resValue("string", "app_name", financeAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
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
    implementation(project(":core:financeui"))
    implementation(project(":core:finance"))
    // the alerts (budget, tax deadline, sync problem): the shared UnifiedPush registration
    implementation(project(":core:push"))
    implementation(project(":core:onboarding"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:network"))
    // SQLite shared with Note and Task: the offline cache of the figures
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
    // Reference screenshots on the JVM (see src/testDebug/.../parity); only run by ./gradlew :app-finance:recordParityShots.
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.ktor.client.mock)
}

apply(from = "../gradle/parity.gradle.kts")

android.testOptions.unitTests.isIncludeAndroidResources = true
