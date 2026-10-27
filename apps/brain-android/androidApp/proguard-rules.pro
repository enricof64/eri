# R8 rules for the Second Brain release build (debug builds skip R8).
#
# Native libraries look up Java classes and methods BY NAME from C/C++ (JNI):
# if R8 renames or drops them, the crash comes at runtime, not at build time.
-keep class com.k2fsa.sherpa.onnx.** { *; }
-keep class ai.onnxruntime.** { *; }
-keep class com.google.ai.edge.litertlm.** { *; }

# Optional references from libraries to classes that are not in the APK
# (Ktor/Netty logging, compile-time annotations): not errors.
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
-dontwarn com.google.errorprone.annotations.**

# Jetpack Glance creates ActionCallback classes BY REFLECTION from their name
# (actionRunCallback<T>): nothing calls the constructor directly, so R8 dropped it
# and every widget button run as a callback silently did nothing in release builds
# (news widget: section chips, Aggiorna, Leggi). Keep the no-arg constructor.
-keep class * implements androidx.glance.appwidget.action.ActionCallback { <init>(); }
