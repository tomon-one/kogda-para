import java.io.File
import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

base {
    archivesName = "kogda-para"
}

val apiOrigin = "https://api.kogda-para-nsk.ru"

android {
    namespace = "ru.whensclass"
    compileSdk {
        version = release(37) { minorApiLevel = 1 }
    }

    defaultConfig {
        applicationId = "ru.whensclass"
        minSdk = 26
        targetSdk = 37
        // Правила нумерации сборок и названия версий описаны в docs/versions.md.
        versionCode = 17
        versionName = "r-Голец.1.3.2"
        buildConfigField("String", "API_ORIGIN", "\"$apiOrigin\"")
    }

    signingConfigs {
        create("release") {
            // Каталог с ключом исключён из Git. Для обновлений нужна прежняя подпись.
            val keysDir = listOf(
                rootDir.parentFile.resolve(".local/keys"),
                File(System.getProperty("user.home"), "WhensClass-keys"),
                File("C:/WhensClass-keys"),
            ).firstOrNull { it.resolve("keystore.properties").isFile } ?: File("C:/WhensClass-keys")
            val props = gradleLocalProperties(keysDir, "keystore.properties")
            val store = props.getProperty("storeFile")
            if (store != null) {
                // Если путь с другой машины недоступен, ищем ключ рядом с keystore.properties.
                storeFile = File(store).takeIf { it.isFile } ?: File(keysDir, File(store).name)
                storePassword = props.getProperty("storePassword")
                keyAlias = props.getProperty("keyAlias")
                keyPassword = props.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        debug {
            // Отдельный идентификатор изолирует данные отладочной сборки.
            applicationIdSuffix = ".debug"
            // Для локальной службы задайте WHENSCLASS_BASE_URL=http://localhost:8081 в local.properties
            // и выполните `adb reverse tcp:8081 tcp:8081`. HTTP разрешён только в debug.
            val local = gradleLocalProperties(rootDir)
            val url = local.getProperty("WHENSCLASS_BASE_URL") ?: apiOrigin
            buildConfigField("String", "BASE_URL", "\"$url\"")
            buildConfigField("String", "CHANNEL", "\"main\"")
        }
        release {
            buildConfigField("String", "BASE_URL", "\"$apiOrigin\"")
            signingConfig = signingConfigs.getByName("release")
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            buildConfigField("String", "CHANNEL", "\"main\"")
        }
        create("candidate") {
            initWith(getByName("release"))
            // Tested устанавливается рядом с основным приложением и хранит данные отдельно.
            // Тип сборки называется candidate, так как Gradle резервирует префикс test.
            applicationIdSuffix = ".tested"
            // Сборки tested получают обновления по отдельному каналу.
            buildConfigField("String", "CHANNEL", "\"tested\"")
            matchingFallbacks += "release"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    // Ограничиваем набор переводов библиотек, чтобы уменьшить APK.
    androidResources {
        localeFilters += listOf("ru", "en")
    }

    // В UTC тесты выявляют подмену времени колледжа местным временем устройства.
    testOptions {
        unitTests.all { it.systemProperty("user.timezone", "UTC") }
    }

    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
        // В сборке нет kotlin-reflect, поэтому метаданные встроенных типов не нужны.
        resources.excludes += listOf("kotlin/**.kotlin_builtins", "DebugProbesKt.bin")
        // R8 удаляет загрузчик многопроцессного DataStore, поэтому библиотеку можно исключить.
        jniLibs.excludes += "**/libdatastore_shared_counter.so"
    }
}

kotlin {
    jvmToolchain(21)
}

/** Номер попытки увеличивается с каждой публикацией tested в пределах одной версии. */
val TESTED_TRY = 5

androidComponents {
    onVariants(selector().withBuildType("candidate")) { variant ->
        variant.outputs.forEach { output ->
            output.versionCode.set(output.versionCode.get()!! * 100 + TESTED_TRY)
            output.versionName.set(output.versionName.get() + "-t$TESTED_TRY")
        }
    }
}

/** Читает локальные настройки сервера или подписи APK. */
fun gradleLocalProperties(root: File, name: String = "local.properties"): Properties {
    val props = Properties()
    val file = File(root, name)
    if (file.exists()) file.inputStream().use { props.load(it) }
    return props
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.activity.compose)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons)

    implementation(libs.androidx.glance.appwidget)

    implementation(libs.androidx.work.runtime.ktx)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.okhttp)

    testImplementation(libs.junit)
}
