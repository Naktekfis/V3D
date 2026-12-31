package id.v3d.app

import android.content.Context
import android.content.SharedPreferences
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import org.json.JSONObject
import java.io.IOException
import java.net.Proxy
import java.net.URI
import java.net.URL
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.X509TrustManager

internal data class Settings(
    val lan: String,
    val vpn: String,
    val token: String,
    val fingerprint: String,
    val mobile: Boolean
) {
    /** Whether this build and this phone have everything needed to connect. */
    val valid get() = lan.isNotBlank() && listOf(lan, vpn).filter(String::isNotEmpty).all(::validUrl) &&
        token.isNotBlank() && token.all { it.code in 33..126 } && normalizedPin.matches(Regex("[0-9a-fA-F]{64}"))

    val normalizedPin get() = fingerprint.filterNot { it.isWhitespace() || it == ':' }

    private fun validUrl(address: String): Boolean = runCatching {
        val uri = URI(address)
        uri.scheme.equals("https", true) && uri.host != null && uri.rawPath in listOf("", "/") &&
            uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null &&
            (uri.port == -1 || uri.port in 1..65535)
    }.getOrDefault(false)

    companion object {
        private fun preferences(context: Context) = context.getSharedPreferences("server", Context.MODE_PRIVATE)

        fun read(context: Context) = from(preferences(context))

        /** Older versions also saved addresses here. Those are ignored: nobody could correct a stale one. */
        fun from(preferences: SharedPreferences) = Settings(
            BuildConfig.SERVER_URL.trim(), BuildConfig.VPN_URL.trim(),
            preferences.getString("token", "").orEmpty().trim().ifEmpty { BuildConfig.PHONE_TOKEN.trim() },
            BuildConfig.CERT_SHA256.trim(), preferences.getBoolean("mobile", false)
        )

        fun saveMobile(context: Context, allowed: Boolean) =
            preferences(context).edit().putBoolean("mobile", allowed).commit()
    }
}

internal class WaitingForNetwork : IOException()
internal class PinRejected : CertificateException()
internal class ModelTooLarge : IOException()
internal class InvalidResponse : IOException("Incomplete response")
internal class ServerError(val status: Int, val body: JSONObject) : IOException(body.optString("message")) {
    fun display(): String = when (status) {
        401, 403 -> "${notAllowed.first} ${notAllowed.second}"
        507 -> "Tempat pembuatan model sedang penuh. Aplikasi akan mencoba lagi."
        else -> message?.takeIf(String::isNotBlank)?.take(600) ?: "Sedang ada gangguan (kode $status)."
    }
}

/** A connection cut during the handshake also arrives as an SSLHandshakeException, and that only means try later. */
internal fun untrusted(error: SSLHandshakeException) =
    generateSequence<Throwable>(error) { it.cause }.any { it is CertificateException }

internal fun permittedNetwork(context: Context, mobile: Boolean): Network? {
    val manager = context.getSystemService(ConnectivityManager::class.java)
    val network = manager.activeNetwork ?: return null
    val capabilities = manager.getNetworkCapabilities(network) ?: return null
    return network.takeIf { mobile || capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED) }
}

internal class Server(private val context: Context, private val settings: Settings) {
    private val hosts = listOf(settings.lan, settings.vpn).filter(String::isNotBlank)
        .map { it.trimEnd('/') }.distinct()
    private var lastHost: String? = null
    private val pinned = SSLContext.getInstance("TLS").apply {
        val pin = settings.normalizedPin.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        init(null, arrayOf(PinnedCertificate(pin)), null)
    }.socketFactory

    fun json(path: String, method: String = "GET", body: JSONObject? = null): JSONObject {
        val bytes = body?.toString()?.toByteArray(Charsets.UTF_8)
        return call(path, method, bytes, "application/json") { connection ->
            if (connection.responseCode == 204) JSONObject() else {
                JSONObject(readText(connection.inputStream))
            }
        }
    }

    fun upload(id: String, offset: Long, total: Long, bytes: ByteArray): Long {
        val headers = mapOf(
            "Content-Range" to "bytes $offset-${offset + bytes.size - 1}/$total",
            "X-Chunk-SHA256" to sha256(bytes)
        )
        return try {
            call("/jobs/$id/source", "PUT", bytes, "application/octet-stream", headers) {
                JSONObject(readText(it.inputStream)).getLong("offset")
            }
        } catch (error: ServerError) {
            if (error.status == 409 && error.body.has("offset")) error.body.getLong("offset")
            else throw error
        }
    }

    fun model(id: String, limit: Long, revision: Int?, consume: (Long, java.io.InputStream) -> Unit) =
        call("/jobs/$id/model.glb") { connection ->
            if (revision != null && connection.getHeaderField("X-Model-Revision")?.toIntOrNull() != revision) {
                throw InvalidResponse()
            }
            val length = connection.getHeaderFieldLong("Content-Length", -1)
            if (length !in 20..limit || connection.getHeaderField("Content-Encoding")
                    ?.let { !it.equals("identity", true) } == true
            ) throw InvalidResponse()
            connection.inputStream.use { consume(length, it) }
        }

    fun putLink(id: String, room: Boolean, bytes: ByteArray): String {
        if (bytes.size > MODEL_LIMIT) throw ModelTooLarge()
        val route = if (room) "room" else "share"
        return call("/jobs/$id/$route", "PUT", bytes, "model/gltf-binary",
            mapOf("X-Content-SHA256" to sha256(bytes))) {
            publicAddress(settings.vpn, JSONObject(readText(it.inputStream)).getString("path")) ?: throw InvalidResponse()
        }
    }

    fun endShare(id: String) {
        json("/jobs/$id/share", "DELETE")
    }

    private fun <T> call(
        path: String,
        method: String = "GET",
        bytes: ByteArray? = null,
        contentType: String = "application/json",
        headers: Map<String, String> = emptyMap(),
        consume: (HttpsURLConnection) -> T
    ): T {
        var lastFailure: IOException? = null
        var tlsFailure: SSLHandshakeException? = null
        val preferred = lastHost
        val order = if (preferred == null) hosts else listOf(preferred) + hosts.filterNot { it == preferred }
        for (host in order) {
            val network = permittedNetwork(context, settings.mobile) ?: throw WaitingForNetwork()
            val connection = network.openConnection(URL("$host/v1$path"), Proxy.NO_PROXY) as HttpsURLConnection
            try {
                connection.sslSocketFactory = pinned
                connection.setHostnameVerifier { _, _ -> true }
                connection.instanceFollowRedirects = false
                connection.requestMethod = method
                // The first address only answers at home; mobile data needs longer to reach the public one.
                connection.connectTimeout = if (host == hosts.first()) 2_500 else 8_000
                connection.readTimeout = 30_000
                connection.setRequestProperty("Authorization", "Bearer ${settings.token}")
                connection.setRequestProperty("Accept-Encoding", "identity")
                headers.forEach(connection::setRequestProperty)
                if (bytes != null) {
                    connection.doOutput = true
                    connection.setRequestProperty("Content-Type", contentType)
                    connection.setFixedLengthStreamingMode(bytes.size)
                    connection.outputStream.use { it.write(bytes) }
                }
                val status = connection.responseCode
                if (status !in 200..299) {
                    val error = runCatching {
                        connection.errorStream?.let { JSONObject(readText(it)) }
                    }.getOrNull() ?: JSONObject()
                    throw ServerError(status, error)
                }
                return consume(connection).also { lastHost = host }
            } catch (error: ServerError) {
                throw error
            } catch (error: InvalidResponse) {
                throw error
            } catch (error: SSLHandshakeException) {
                if (untrusted(error)) tlsFailure = error else lastFailure = IOException(error)
            } catch (error: IOException) {
                lastFailure = error
            } finally {
                connection.disconnect()
            }
        }
        throw tlsFailure ?: lastFailure ?: WaitingForNetwork()
    }

    private fun readText(input: java.io.InputStream): String = input.buffered().use { source ->
        val result = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(8192)
        while (true) {
            val count = source.read(buffer)
            if (count < 0) break
            result.write(buffer, 0, count)
            if (result.size() > 512 * 1024) throw InvalidResponse()
        }
        result.toString("UTF-8")
    }
}

internal class PinnedCertificate(private val pin: ByteArray) : X509TrustManager {
    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()

    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        throw CertificateException()
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        val certificate = chain?.firstOrNull() ?: throw PinRejected()
        val actual = MessageDigest.getInstance("SHA-256").digest(certificate.encoded)
        if (!MessageDigest.isEqual(pin, actual)) throw PinRejected()
        certificate.checkValidity()
    }
}

internal fun sha256(bytes: ByteArray) = MessageDigest.getInstance("SHA-256")
    .digest(bytes).joinToString("") { "%02x".format(it.toInt() and 255) }

internal fun publicAddress(vpn: String, path: String): String? {
    if (!Regex("/s/[A-Za-z0-9_-]{16,128}").matches(path)) return null
    val uri = runCatching { URI(vpn) }.getOrNull() ?: return null
    if (!uri.scheme.equals("https", true) || uri.rawUserInfo != null ||
        uri.rawPath !in listOf("", "/") || uri.rawQuery != null || uri.rawFragment != null
    ) return null
    val host = uri.host ?: return null
    return URI("https", null, host, -1, path, null, null).toASCIIString()
}
