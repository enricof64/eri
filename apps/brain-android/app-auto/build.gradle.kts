// SPDX-License-Identifier: AGPL-3.0-only
// :app-auto — "ERI Auto": ERI in Android Auto and nothing else (SPEC: scripts/spec-new.py «eri-auto»).
// A small companion app meant for Google Play (the only source Android Auto trusts for Car App
// Library apps), so it asks for the bare minimum: microphone, calls, contacts. NO SMS, no
// notification access, no call log, no calendar, no location: nothing that Play treats as a
// restricted permission. It talks to the server directly, like ERI Chat; it shares nothing with
// the other apps through signature permissions (its signing key may differ), and its own
// onboarding is the token or the QR code.
//
// SDK levels, versioning, signing and R8: `brain.android.application`
// (build-logic/), the same as the other apps of the family.
plugins {
    alias(libs.plugins.brain.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

// Everything deployment-specific is a Gradle property or an environment
// variable; nothing personal is baked into the code.
fun setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }

/** This app's id (`.debug` is appended for debug builds). */
val autoApplicationId = setting("brain.auto.applicationId", "BRAIN_AUTO_APPLICATION_ID") ?: "io.github.enricof64.eri.auto"
/** Launcher name. */
val autoAppName = setting("brain.auto.appName", "BRAIN_AUTO_APP_NAME") ?: "ERI Auto"
/** Server pre-filled in onboarding; empty = the user types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.auto"

    defaultConfig {
        applicationId = autoApplicationId
        resValue("string", "app_name", autoAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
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
    implementation(project(":core:onboarding"))
    implementation(project(":core:designsystem"))
    // ApiHistorySource and PhoneTimer: the call lands in ERI Chat's history like a voice chat (SPEC §170)
    implementation(project(":core:chatui"))
    implementation(project(":core:network"))
    // the voice session, the car microphone and the phone tools
    implementation(project(":core:assist"))
    // SPEC §170: Car App Library (templates + CarAudioRecord); projected = Android Auto on the phone
    implementation(libs.androidx.car.app)
    implementation(libs.androidx.car.app.projected)

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
}
