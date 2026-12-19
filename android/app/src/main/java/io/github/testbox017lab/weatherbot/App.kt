package io.github.testbox017lab.weatherbot

import android.app.Application
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions

/**
 * Запуск Firebase вручную: ключи своего пакета сборка кладёт в BuildConfig.FB_* из google-services.json
 * (у обычного приложения и «Погода · Funnel» — разные клиенты Firebase). Нет ключей — приложение без push.
 */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        if (BuildConfig.FB_APP_ID.isNotEmpty() && FirebaseApp.getApps(this).isEmpty()) {
            runCatching {
                FirebaseApp.initializeApp(
                    this,
                    FirebaseOptions.Builder()
                        .setApplicationId(BuildConfig.FB_APP_ID)
                        .setApiKey(BuildConfig.FB_API_KEY)
                        .setProjectId(BuildConfig.FB_PROJECT_ID)
                        .setGcmSenderId(BuildConfig.FB_SENDER_ID)
                        .build(),
                )
            }
        }
    }
}
