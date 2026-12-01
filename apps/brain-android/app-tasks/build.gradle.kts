// SPDX-License-Identifier: AGPL-3.0-only
// :app-tasks — "ERI Task": offline-first tasks on the person's own task store.
// The tasks live behind brain-assist's TaskBackend (SPEC §36: CalDAV VTODO on
// the person's Nextcloud, or their own Vikunja); the app talks only
// to `/v1/tasks`, keeps a local SQLite copy that is the source of truth for the
// UI and syncs it (ctag per list, If-Match, field-level merge on conflicts).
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
val tasksApplicationId = setting("brain.tasks.applicationId", "BRAIN_TASKS_APPLICATION_ID") ?: "io.github.enricof64.eri.tasks"
/** Second Brain's id: its profile, and its Assist pill for voice quick add (same suffix rule). */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"
/** ERI Chat's id, for «Chiedi a ERI» on a task (same suffix rule). */
val chatApplicationId = setting("brain.chat.applicationId", "BRAIN_CHAT_APPLICATION_ID") ?: "io.github.enricof64.eri.chat"
val chatAppName = setting("brain.chat.appName", "BRAIN_CHAT_APP_NAME") ?: "ERI Chat"
/** Launcher name. */
val tasksAppName = setting("brain.tasks.appName", "BRAIN_TASKS_APP_NAME") ?: "ERI Task"
/** Server pre-filled in onboarding; empty = the user types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""
/** Assistant name used until the server says otherwise (`/v1/me` → `assistant_name`); empty = generic. */
val assistantName = setting("brain.assistantName", "BRAIN_ASSISTANT_NAME") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.tasks"

    defaultConfig {
        applicationId = tasksApplicationId
        resValue("string", "app_name", tasksAppName)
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
    // ERI's own speech-to-text for the orb (ServerDictation, SPEC 445); never the phone's recogniser
    implementation(project(":core:assist"))
    // SQLite shared with iOS: SQL layer, schemas, store logic and models (SPEC §210).
    implementation(project(":core:store"))
    // The tasks engine shared with iOS: models, store, sync engine, server API, date logic (SPEC §231).
    implementation(project(":core:tasks"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.ktor.client.core)
    implementation(libs.androidx.core.ktx)
    // ERI Task's own push for shared lists (SPEC §36.9): the shared UnifiedPush registration (:core:push)
    implementation(project(":core:push"))
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    // Sync when the network comes back, also with the app closed (Apache-2.0, no GMS).
    implementation(project(":core:sync"))  // brings WorkManager
    // «Oggi» home-screen widget with quick add (Jetpack Glance, as ERI Chat's widgets).
    implementation(libs.androidx.glance.appwidget)
    implementation(libs.androidx.glance.material3)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.ktor.client.mock)
    // Reference screenshots on the JVM (see src/testDebug/.../parity); skipped unless PARITY_SHOTS_DIR is set.
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
}
