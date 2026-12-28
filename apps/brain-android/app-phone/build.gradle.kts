// SPDX-License-Identifier: MPL-2.0
// :app-phone — "ERI Phone": the phone dialer of the ERI family (SPEC brain-assist §189).
// P1 = a secondary dialer: keypad with T9, favourites, recents, contacts, «Chiama con»
// (cellular / WhatsApp / WhatsApp Business / ask) per contact synced through
// /v1/app/settings, the Brain's caller card, an in-call preview and live companion,
// «dopo la chiamata», and an EXPERIMENTAL call recorder through Shizuku. Calls go
// through the system; the default-dialer role (InCallService) is P2.
//
// SDK levels, versioning, signing and R8: `brain.android.application` (build-logic/).
plugins {
    alias(libs.plugins.brain.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

fun setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }

/** This app's id (`.debug` is appended for debug builds). */
val phoneApplicationId = setting("brain.phone.applicationId", "BRAIN_PHONE_APPLICATION_ID") ?: "io.github.enricof64.eri.phone"
/** Second Brain's id: its profile can be shared with this app (same suffix rule). */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"
/** ERI Message's id (Obj 4: the "ERI Message" row on the contact card) — same default/suffix
 * rule as [phoneApplicationId]/[secondBrainApplicationId], read from `app-messaggi`'s own
 * `build.gradle.kts` default rather than guessed. */
val messaggiApplicationId = setting("brain.messaggi.applicationId", "BRAIN_MESSAGGI_APPLICATION_ID") ?: "io.github.enricof64.eri.messaggi"
/** ERI Chat's id: the pinned «call the assistant» Favourites row hands the voice call to it. */
val chatApplicationId = setting("brain.chat.applicationId", "BRAIN_CHAT_APPLICATION_ID") ?: "io.github.enricof64.eri.chat"
val phoneAppName = setting("brain.phone.appName", "BRAIN_PHONE_APP_NAME") ?: "ERI Phone"
/** Server pre-filled in onboarding; empty = the user types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.phone"

    defaultConfig {
        applicationId = phoneApplicationId
        resValue("string", "app_name", phoneAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
    }

    buildTypes {
        getByName("debug") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted("$secondBrainApplicationId.debug"))
            buildConfigField("String", "MESSAGGI_PACKAGE", quoted("$messaggiApplicationId.debug"))
            buildConfigField("String", "CHAT_PACKAGE", quoted("$chatApplicationId.debug"))
            manifestPlaceholders["secondBrainPackage"] = "$secondBrainApplicationId.debug"
            manifestPlaceholders["messaggiPackage"] = "$messaggiApplicationId.debug"
            manifestPlaceholders["chatPackage"] = "$chatApplicationId.debug"
        }
        getByName("release") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted(secondBrainApplicationId))
            buildConfigField("String", "MESSAGGI_PACKAGE", quoted(messaggiApplicationId))
            buildConfigField("String", "CHAT_PACKAGE", quoted(chatApplicationId))
            manifestPlaceholders["secondBrainPackage"] = secondBrainApplicationId
            manifestPlaceholders["messaggiPackage"] = messaggiApplicationId
            manifestPlaceholders["chatPackage"] = chatApplicationId
        }
    }

    // Robolectric needs the merged resources and manifest (Android reference screenshots, src/testDebug/.../parity).
    testOptions.unitTests.isIncludeAndroidResources = true

    buildFeatures {
        compose = true
        // the Shizuku UserService of the experimental recorder (src/main/aidl)
        aidl = true
    }

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
    }
}

apply(from = "../gradle/parity.gradle.kts")

dependencies {
    implementation(project(":core:onboarding"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:network"))
    // dictation with ERI's own streamed speech-to-text (the same session ERI Note and ERI Task use) for the after-call note
    implementation(project(":core:assist"))
    // the strings (Compose Resources) and the platform-free part of ERI Phone (SPEC §540)
    implementation(project(":core:phone"))
    // the assistant's incoming call (SPEC 1006): this app's own UnifiedPush registration, app = "phone"
    implementation(project(":core:push"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.ktor.client.core)
    implementation(libs.androidx.core.ktx)
    // the after-call notes outbox: uploads when the network is back, survives a process death
    implementation(libs.androidx.work.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    // experimental call recording (Apache-2.0): the API and the provider that receives Shizuku's binder
    implementation(libs.shizuku.api)
    implementation(libs.shizuku.provider)
    implementation(libs.compose.ui.tooling.preview)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    // Reference screenshots on the JVM (see src/testDebug/.../parity); only run by ./gradlew :app-phone:recordParityShots.
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
}
