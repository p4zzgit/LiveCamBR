plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "br.livecambr.mobile"
    compileSdk = 35
    defaultConfig {
        applicationId = "br.livecambr.mobile"
        minSdk = 24
        targetSdk = 35
        versionCode = 1
        versionName = "1.0"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("io.getstream:stream-webrtc-android:1.3.8")      // WebRTC (org.webrtc)
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")  // leitor de QR Code
}
