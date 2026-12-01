// SPDX-License-Identifier: AGPL-3.0-only
// :app-chat — "ERI Chat": chats organised by project, on top of the shared core.
// Profile onboarding (token, QR or "use the Second Brain profile"), then the
// conversation history (SPEC §16: projects, categories, search, branches) with
// turns streamed over the Assist WebSocket as `client: "chat"`.
//
// SDK levels, versioning, signing and R8: `brain.android.application`
// (build-logic/), the same as Second Brain.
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
val chatApplicationId = setting("brain.chat.applicationId", "BRAIN_CHAT_APPLICATION_ID") ?: "io.github.enricof64.eri.chat"
/** Second Brain's id, to ask it for its profile (same suffix rule). */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"
// SPEC §189.31: the `call` tool hands calls to ERI Telefono of the same build type
val phoneApplicationId = setting("brain.phone.applicationId", "BRAIN_PHONE_APPLICATION_ID") ?: "io.github.enricof64.eri.phone"
/** Launcher name. */
val chatAppName = setting("brain.chat.appName", "BRAIN_CHAT_APP_NAME") ?: "ERI Chat"
/** Server pre-filled in onboarding; empty = the user types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""
/** Assistant name used until the server says otherwise (`/v1/me` → `assistant_name`); empty = generic. */
val assistantName = setting("brain.assistantName", "BRAIN_ASSISTANT_NAME") ?: ""
/** Model asked for by the "Reason" toggle (must be in the server's `models_allowed`); empty = no toggle. */
val reasoningModel = setting("brain.chat.reasoningModel", "BRAIN_CHAT_REASONING_MODEL") ?: "eri-high"

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.chat"

    defaultConfig {
        applicationId = chatApplicationId
        resValue("string", "app_name", chatAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
        buildConfigField("String", "ASSISTANT_NAME", quoted(assistantName))
        buildConfigField("String", "REASONING_MODEL", quoted(reasoningModel))
    }

    buildTypes {
        // A debug chat pairs with a debug Second Brain, a release one with a release one.
        getByName("debug") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted("$secondBrainApplicationId.debug"))
            manifestPlaceholders["secondBrainPackage"] = "$secondBrainApplicationId.debug"
            buildConfigField("String", "PHONE_PACKAGE", quoted("$phoneApplicationId.debug"))
            manifestPlaceholders["phonePackage"] = "$phoneApplicationId.debug"
        }
        getByName("release") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted(secondBrainApplicationId))
            manifestPlaceholders["secondBrainPackage"] = secondBrainApplicationId
            buildConfigField("String", "PHONE_PACKAGE", quoted(phoneApplicationId))
            manifestPlaceholders["phonePackage"] = phoneApplicationId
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
    // the conversation logic (ConversationReducer, UiMessage, StepTimeline) shared with iOS (SPEC §212)
    implementation(project(":core:chatui"))
    // the «Serve a te» card shared with ERI Brain's Today (SPEC §421)
    implementation(project(":core:today"))
    implementation(project(":core:network"))
    // voice: dictation and the in-chat voice mode reuse the Assist's audio and session
    implementation(project(":core:assist"))
    // SPEC §170 «ERI Chat in auto»: Car App Library (templates + CarAudioRecord); projected =
    // Android Auto on the phone (CarAudioRecord's implementation is loaded from it at runtime)
    implementation(libs.androidx.car.app)
    implementation(libs.androidx.car.app.projected)

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    // ERI Chat's own push (SPEC §4.A.3): the shared UnifiedPush registration (:core:push)
    implementation(project(":core:push"))
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.compose.bom))
    // home-screen widgets «ERI rapido» and «Oggi»
    implementation(libs.androidx.glance.appwidget)
    implementation(libs.androidx.glance.material3)
    // Glance pulls WorkManager 2.7.1 (Room 2.2.5) transitively; its R8 rule keeps
    // WorkDatabase_Impl but not the no-arg constructor Room calls by reflection, so
    // the release crashed at startup. Pin the catalog version, like the other apps.
    implementation(libs.androidx.work.runtime.ktx)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    // Reference screenshots on the JVM (see src/testDebug/.../parity); only run by ./gradlew recordParityShots.
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
}
