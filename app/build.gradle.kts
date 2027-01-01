plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.lynn224.wgexact"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.lynn224.wgexact"
        minSdk = 24
        targetSdk = 34
        versionCode = 1
        versionName = "0.4.11-exact"

        ndk {
            abiFilters += listOf("arm64-v8a", "armeabi-v7a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

chaquopy {
    defaultConfig {
        version = "3.11"
        buildPython("python3.11")
        pip {
            install("pydantic==1.10.13")
            install("fastapi==0.99.1")
            install("uvicorn==0.23.2")
            install("python-multipart")
            install("pillow")
            install("openpyxl")
            install("lxml")
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.12.0")
    implementation("androidx.appcompat:appcompat:1.6.1")
    implementation("com.google.android.material:material:1.11.0")
}
