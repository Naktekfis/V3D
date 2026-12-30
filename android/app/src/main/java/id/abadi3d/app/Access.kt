package id.abadi3d.app

import android.content.Context

/** Gives this phone its own access the first time; afterwards it only reads what was saved. */
internal object Access {
    fun ready(context: Context) = Settings.read(context).valid

    /**
     * Blocking, so call it off the main thread. Returns null when this build has no server address.
     * Throws ServerError when refused and another IOException when the server cannot be reached.
     */
    @Synchronized
    fun enter(context: Context): Settings? {
        val saved = Settings.read(context)
        if (saved.token.isNotBlank()) return saved.takeIf { it.valid }
        if (!saved.copy(token = "-").valid) return null
        // A few hundred bytes, so mobile data is fine even when uploads wait for WiFi.
        val token = Server(context, saved.copy(mobile = true)).json("/register", "POST").getString("token")
        if (!saved.copy(token = token).valid) throw InvalidResponse()
        context.getSharedPreferences("server", Context.MODE_PRIVATE).edit().putString("token", token).commit()
        return Settings.read(context)
    }
}
