import java.net.URI

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.ksp)
    alias(libs.plugins.hilt)
    alias(libs.plugins.room)
}

val serverUrl = providers.gradleProperty("BASE_URL").orElse("http://10.0.2.2:8000/").get()
val debugUri = URI(serverUrl)
require(debugUri.scheme in listOf("https", "http") && debugUri.host != null &&
    debugUri.userInfo == null && debugUri.query == null && debugUri.fragment == null && serverUrl.endsWith("/")
) { "Укажите BASE_URL с адресом сервера и завершающим /." }

android {
    namespace = "ru.roomreconstruction"
    compileSdk = 37

    defaultConfig {
        applicationId = "ru.roomreconstruction"
        minSdk = 23
        targetSdk = 37
        versionCode = 6
        versionName = "0.6.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        debug {
            buildConfigField("String", "BASE_URL", "\"$serverUrl\"")
        }
        release {
            val secureUrl = serverUrl.replaceFirst(Regex("^http:"), "https:")
            buildConfigField("String", "BASE_URL", "\"$secureUrl\"")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }
}

room {
    schemaDirectory("$projectDir/schemas")
}

dependencies {
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.foundation)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.preview)
    debugImplementation(libs.androidx.compose.tooling)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.navigation.compose)

    implementation(libs.hilt.android)
    implementation(libs.androidx.hilt.compose)
    ksp(libs.hilt.compiler)
    implementation(libs.androidx.room.runtime)
    ksp(libs.androidx.room.compiler)
    implementation(libs.coroutines.android)

    implementation(libs.retrofit)
    implementation(libs.okhttp)
    implementation(libs.androidx.work.runtime)
    implementation(libs.bundles.camerax)
    implementation(libs.androidx.exif)

    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.androidx.test.junit)
    androidTestImplementation(libs.androidx.test.espresso)
    androidTestImplementation(libs.androidx.compose.test)
    testImplementation(libs.junit)
    testImplementation(libs.coroutines.test)
}
