package com.fhorschig.radioprogram

import android.app.Application
import com.fhorschig.radioprogram.core.AppContainer

class RadioApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}
