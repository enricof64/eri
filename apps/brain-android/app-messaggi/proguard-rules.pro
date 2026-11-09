# R8 rules for the ERI Messaggi release build (debug builds skip R8).
# kotlinx.serialization needs its generated serializers kept by name.
-keepattributes *Annotation*, InnerClasses
-dontnote kotlinx.serialization.AnnotationsKt
-keepclassmembers class kotlinx.serialization.json.** {
    *** Companion;
}
-keepclasseswithmembers class **$$serializer {
    *** INSTANCE;
}
