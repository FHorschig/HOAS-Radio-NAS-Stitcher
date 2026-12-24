package com.friedrichhauser.radio

import android.app.Application
import com.friedrichhauser.radio.core.AppContainer

class RadioApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}
