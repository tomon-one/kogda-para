package ru.whensclass.data

import android.content.Context
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.nio.ByteBuffer
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64
import java.util.Date
import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import ru.whensclass.BuildConfig
import kotlin.random.Random

internal class AttestationBackoff {
    enum class Attempt {
        START, RETRY;

        fun delayMillis(fromScreenTick: Boolean): Long = when {
            this == START -> Random.nextLong(1_000L, 20_000L)
            // На открытом экране повтор уже запланирован. После паузы распределяем запросы по времени, чтобы избежать пика к звонку.
            fromScreenTick -> 0L
            else -> Random.nextLong(1_000L, 120_000L)
        }
    }

    private var nextAt = 0L
    private var pending = false

    @Synchronized
    fun begin(now: Long, retryOnly: Boolean): Attempt? {
        if (now < nextAt || (retryOnly && !pending)) return null
        nextAt = now + Random.nextLong(600_000L, 1_200_000L)
        if (!pending) return Attempt.START
        pending = false
        return Attempt.RETRY
    }

    @Synchronized
    fun limited(now: Long, attempt: Attempt) {
        // Запросы расписания привязаны к звонкам. Один повтор распределяем на всё окно пропуска.
        pending = attempt == Attempt.START
        nextAt = now + if (pending) Random.nextLong(60_000L, 1_740_000L) else 1_800_000L
    }
}

internal class AttestationSession(context: Context) {
    private val preferences = context.getSharedPreferences("api_quota_${origin.host}", Context.MODE_PRIVATE)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val keys by lazy { KeyStore.getInstance("AndroidKeyStore").apply { load(null) } }
    @Volatile private var issued = preferences.getString("token", null)?.takeIf(TOKEN::matches)
    private val backoff = AttestationBackoff()

    private fun token(): String? = issued?.takeIf {
        val expires = it.substringBefore('.').toLongOrNull() ?: return@takeIf false
        expires > System.currentTimeMillis() / 1000
    }

    fun signed(request: Request): Request {
        val ticket = token() ?: return request
        return try {
            signRequest(request, ticket, keys.getKey(ALIAS, null) as PrivateKey)
        } catch (_: Exception) {
            // После восстановления данных приложения ключ может отсутствовать.
            synchronized(this) {
                if (issued == ticket) {
                    issued = null
                    preferences.edit().remove("token").apply()
                }
            }
            request
        }
    }

    fun renewWhenNeeded(client: OkHttpClient, retryOnly: Boolean = false) {
        if (token() != null) return
        val attempt = backoff.begin(SystemClock.elapsedRealtime(), retryOnly) ?: return
        scope.launch {
            delay(attempt.delayMillis(fromScreenTick = retryOnly))
            val ticket = runCatching {
                if (issued != null) keys.deleteEntry(ALIAS)
                renew(client, attempt)
            }.getOrNull()
            if (ticket != issued) {
                preferences.edit().putString("token", ticket).apply()
                issued = ticket
            }
        }
    }

    private fun renew(client: OkHttpClient, attempt: AttestationBackoff.Attempt): String? {
        val direct = client.newBuilder().cache(null).followRedirects(false)
            .followSslRedirects(false).build()
        fun post(path: String, data: String): Response {
            val request = Request.Builder().url("${BuildConfig.API_ORIGIN}/v2/attestation/$path")
                .post(data.toRequestBody("application/json".toMediaType())).build()
            return direct.newCall(request).execute().also {
                if (it.code == 429) backoff.limited(SystemClock.elapsedRealtime(), attempt)
            }
        }

        val challenge = post("challenge", "{}").use {
            if (it.code != 200) return null
            JSONObject(it.body.string())
        }
        val nonce = Base64.getDecoder().decode(challenge.getString("challenge"))
        val proof = Base64.getDecoder().decode(challenge.getString("proof"))
        require(nonce.size == 32 && proof.size == 32)
        val generator = KeyPairGenerator.getInstance("EC", "AndroidKeyStore")
        generator.initialize(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setKeyValidityEnd(Date(System.currentTimeMillis() + 32 * 60_000L))
            .setAttestationChallenge(nonce).build())
        val key = generator.generateKeyPair()
        var ticket: String? = null
        try {
            val chain = keys.getCertificateChain(ALIAS)
            require(chain.size in 2..8)
            fun encode(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)
            val payload = JSONObject().put("package", BuildConfig.APPLICATION_ID)
                .put("challenge", challenge.getString("challenge"))
                .put("signature", encode(sign(key.private, proof)))
                .put("chain", JSONArray(chain.map { encode(it.encoded) })).toString()
            ticket = post("complete", payload).use { response ->
                if (response.code != 204) return null
                response.header(HEADER)?.takeIf {
                    TOKEN.matches(it) && it.substringAfterLast('.') == encode(key.public.encoded)
                }
            }
            return ticket
        } finally {
            if (ticket == null) keys.deleteEntry(ALIAS)
        }
    }

    companion object {
        private const val ALIAS = "wc-attested-session"
        private const val HEADER = "X-WhensClass-Quota"
        private val origin = BuildConfig.API_ORIGIN.toHttpUrl()
        fun accepts(url: HttpUrl): Boolean =
            url.scheme == origin.scheme && url.host == origin.host && url.port == origin.port &&
                url.encodedPath.startsWith("/v2/") && !url.encodedPath.startsWith("/v2/attestation/")

        private val TOKEN = Regex("""[0-9]{10}\.[0-9a-f]{32}\.[0-9a-f]{64}\.[A-Za-z0-9+/]{122}==""")

        private fun sign(key: PrivateKey, bytes: ByteArray) =
            Signature.getInstance("SHA256withECDSA").run {
                initSign(key)
                update(bytes)
                sign()
            }

        internal fun signRequest(request: Request, ticket: String, key: PrivateKey): Request {
            val url = request.url
            require(request.method == "GET" && accepts(url))
            val target = url.encodedPath + (url.encodedQuery?.let { "?$it" } ?: "")
            val stamp = System.currentTimeMillis() / 1000
            val nonce = UUID.randomUUID().toString().replace("-", "")
            val data = "GET\n${BuildConfig.API_ORIGIN}$target\n$ticket\n$stamp\n$nonce"
            val raw = rawSignature(sign(key, data.toByteArray()))
            val proof = "$stamp.$nonce.${Base64.getEncoder().encodeToString(raw)}"
            return request.newBuilder().header(HEADER, ticket).header("X-WhensClass-Proof", proof).build()
        }

        // Android Keystore возвращает два целых в DER, Web Crypto ждёт по 32 байта на каждое.
        private fun rawSignature(der: ByteArray): ByteArray {
            val input = ByteBuffer.wrap(der)
            require(input.get().toInt() == 0x30 && input.get().toInt() == input.remaining())
            val raw = ByteArray(64)
            for (end in intArrayOf(32, 64)) {
                require(input.get().toInt() == 2)
                var size = input.get().toInt()
                if (size == 33) {
                    require(input.get().toInt() == 0)
                    size--
                }
                require(size in 1..32)
                input.get(raw, end - size, size)
            }
            require(!input.hasRemaining())
            return raw
        }
    }
}
