// SPDX-License-Identifier: MPL-2.0
import com.android.build.api.dsl.LibraryExtension
import org.gradle.api.Plugin
import org.gradle.api.Project

/** Plain Android library (Compose UI, platform code): `brain.android.library`. */
class AndroidLibraryConventionPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("com.android.library")
        pluginManager.apply("org.jetbrains.kotlin.android")
        extensions.configure(LibraryExtension::class.java) {
            configureAndroidCommon(this)
            // A library's R8 rules travel with it into every app that uses it.
            defaultConfig.consumerProguardFiles("consumer-rules.pro")
        }
        configureKotlinAndroid()
    }
}
