package id.abadi3d.app

import android.content.Context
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
    fun validate(): String? {
        if (lan.isBlank()) return "Masukkan alamat HTTPS server LAN."
        if (listOf(lan, vpn).filter(String::isNotEmpty).any { !validUrl(it) }) {
            return "Gunakan alamat HTTPS server tanpa jalur, misalnya https://nama-server:8443."
        }
        if (token.isBlank() || token.any { it.code !in 33..126 }) return "Masukkan token server."
        if (!normalizedPin.matches(Regex("[0-9a-fA-F]{64}"))) {
            return "Masukkan sidik jari SHA-256 sertifikat, 64 digit heksadesimal."
        }
        return null
    }

    val normalizedPin get() = fingerprint.filterNot { it.isWhitespace() || it == ':' }

    private fun validUrl(address: String): Boolean = runCatching {
        val uri = URI(address)
        uri.scheme.equals("https", true) && uri.host != null && uri.rawPath in listOf("", "/") &&
            uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null &&
            (uri.port == -1 || uri.port in 1..65535)
    }.getOrDefault(false)

    fun save(context: Context): Boolean = context.getSharedPreferences("server", Context.MODE_PRIVATE)
        .edit().putString("lan", lan).putString("vpn", vpn).putString("token", token)
        .putString("fingerprint", fingerprint).putBoolean("mobile", mobile).commit()

    companion object {
        fun read(context: Context): Settings {
            val preferences = context.getSharedPreferences("server", Context.MODE_PRIVATE)
            return Settings(
                preferences.getString("lan", BuildConfig.SERVER_URL).orEmpty().trim(),
                preferences.getString("vpn", BuildConfig.VPN_URL).orEmpty().trim(),
                preferences.getString("token", BuildConfig.PHONE_TOKEN).orEmpty().trim(),
                preferences.getString("fingerprint", BuildConfig.CERT_SHA256).orEmpty().trim(),
                preferences.getBoolean("mobile", false)
            )
        }
    }
}

internal class WaitingForNetwork : IOException()
internal class PinRejected : CertificateException()
internal class InvalidResponse : IOException("Respons server tidak lengkap.")
internal class ServerError(val status: Int, val body: JSONObject) : IOException(body.optString("message")) {
    fun display(): String = when (status) {
        401, 403 -> "Token server ditolak. Periksa Pengaturan."
        507 -> "Ruang server tidak cukup. Aplikasi akan mencoba lagi."
        else -> message?.takeIf(String::isNotBlank)?.take(600) ?: "Server menolak permintaan (HTTP $status)."
    }
}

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

    fun check() {
        json("/health")
        call("/jobs") { Unit }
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

    fun model(id: String, limit: Long, consume: (Long, java.io.InputStream) -> Unit) =
        call("/jobs/$id/model.glb") { connection ->
            val length = connection.getHeaderFieldLong("Content-Length", -1)
            if (length !in 20..limit || connection.getHeaderField("Content-Encoding")
                    ?.let { !it.equals("identity", true) } == true
            ) throw InvalidResponse()
            connection.inputStream.use { consume(length, it) }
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
                connection.connectTimeout = 2_500
                connection.readTimeout = 15_000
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
                tlsFailure = error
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
