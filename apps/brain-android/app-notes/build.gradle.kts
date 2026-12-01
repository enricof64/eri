// SPDX-License-Identifier: AGPL-3.0-only
// :app-notes — "ERI Note": offline-first notes on top of the shared core.
// The notes live in the user's Nextcloud Notes (SPEC §24, `/v1/notes` on the
// server); the phone keeps a local SQLite copy that is the source of truth for
// the UI, and a sync engine pushes local edits and pulls server changes.
//
// SDK levels, versioning, signing and R8: `brain.android.application`
// (build-logic/), the same as Second Brain and ERI Chat.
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
val notesApplicationId = setting("brain.notes.applicationId", "BRAIN_NOTES_APPLICATION_ID") ?: "io.github.enricof64.eri.notes"
/** Second Brain's id, to ask it for its profile (same suffix rule). */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"
/** ERI Chat's id, for «Ask the assistant about this note» (same suffix rule). */
val chatApplicationId = setting("brain.chat.applicationId", "BRAIN_CHAT_APPLICATION_ID") ?: "io.github.enricof64.eri.chat"
/** ERI Chat's launcher name, for «ask about this note» when it is missing. */
val chatAppName = setting("brain.chat.appName", "BRAIN_CHAT_APP_NAME") ?: "ERI Chat"
/** Launcher name. */
val notesAppName = setting("brain.notes.appName", "BRAIN_NOTES_APP_NAME") ?: "ERI Note"
/** Server pre-filled in onboarding; empty = the user types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""
/** Assistant name used until the server says otherwise (`/v1/me` → `assistant_name`); empty = generic. */
val assistantName = setting("brain.assistantName", "BRAIN_ASSISTANT_NAME") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.notes"

    defaultConfig {
        applicationId = notesApplicationId
        resValue("string", "app_name", notesAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
        buildConfigField("String", "ASSISTANT_NAME", quoted(assistantName))
        buildConfigField("String", "CHAT_APP_NAME", quoted(chatAppName))
    }

    buildTypes {
        // A debug app pairs with debug siblings, a release one with release ones.
        getByName("debug") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted("$secondBrainApplicationId.debug"))
            buildConfigField("String", "CHAT_PACKAGE", quoted("$chatApplicationId.debug"))
            manifestPlaceholders["secondBrainPackage"] = "$secondBrainApplicationId.debug"
            manifestPlaceholders["chatPackage"] = "$chatApplicationId.debug"
        }
        getByName("release") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted(secondBrainApplicationId))
            buildConfigField("String", "CHAT_PACKAGE", quoted(chatApplicationId))
            manifestPlaceholders["secondBrainPackage"] = secondBrainApplicationId
            manifestPlaceholders["chatPackage"] = chatApplicationId
        }
    }

    buildFeatures {
        compose = true
    }

    // Robolectric needs the merged resources and manifest (Android reference screenshots, src/testDebug/.../parity).
    testOptions.unitTests.isIncludeAndroidResources = true

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
    }
}

apply(from = "../gradle/parity.gradle.kts")

dependencies {
    implementation(project(":core:onboarding"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:network"))
    // SQLite shared with iOS: SQL layer, schemas, store logic and models (SPEC §210).
    implementation(project(":core:store"))
    // The notes engine shared with iOS: store, sync engine, formatting model, block editor (SPEC §228).
    implementation(project(":core:notes"))
    // Ticket #44: the shared live-dictation session (mic, VAD, partials) also used by ERI Chat.
    implementation(project(":core:assist"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    // Sync when the network comes back, also with the app closed (Apache-2.0, no GMS).
    implementation(project(":core:sync"))  // brings WorkManager
    // Own push (SPEC §185, the shared registration in :core:push) and the home widget, as in ERI Task.
    implementation(project(":core:push"))
    implementation(libs.androidx.glance.appwidget)
    implementation(libs.androidx.glance.material3)
    implementation(platform(libs.compose.bom))
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.ktor.client.mock)
    // Reference screenshots on the JVM (see src/testDebug/.../parity); only run by ./gradlew recordParityShots.
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
}
