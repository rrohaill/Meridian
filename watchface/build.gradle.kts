import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
}

// The upload key for Google Play. keystore.properties is not checked in; without it the
// release build is left unsigned. See play-store/README.md.
val keystoreProperties = Properties().apply {
    val file = rootProject.file("keystore.properties")
    if (file.exists()) file.inputStream().use { load(it) }
}

android {
    namespace = "dev.rrohaill.meridian"
    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId = "dev.rrohaill.meridian"
        // Watch Face Format version 4 (the Reference element) needs Wear OS 6.
        minSdk = 36
        targetSdk = 37
        versionCode = 1
        versionName = "1.0.0"

    }

    signingConfigs {
        if (keystoreProperties.containsKey("storeFile")) {
            create("release") {
                storeFile = rootProject.file(keystoreProperties.getProperty("storeFile"))
                storePassword = keystoreProperties.getProperty("storePassword")
                keyAlias = keystoreProperties.getProperty("keyAlias")
                keyPassword = keystoreProperties.getProperty("keyPassword")
            }
        }
    }

    // Same setup as the official Watch Face Format samples: a watch face APK must
    // contain resources only.
    buildTypes {
        debug {
            // R8 drops the generated R classes and API stubs, so no dex is packaged.
            isMinifyEnabled = true
        }
        release {
            // Resource shrinking must stay off (the default): nothing in code refers
            // to res/raw/watchface.xml, the preview or the strings, so the shrinker
            // would strip the whole watch face.
            //noinspection NotShrinkingResources
            isMinifyEnabled = true
            signingConfig = signingConfigs.findByName("release")
        }
    }
    enableKotlin = false
}

dependencies {
}
