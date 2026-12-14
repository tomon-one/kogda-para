package ru.whensclass.data

import android.content.Context
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import ru.whensclass.BuildConfig
import kotlin.random.Random

internal class AttestationSession(context: Context, private val base: String) {
    private val preferences = context.getSharedPreferences("api_quota", Context.MODE_PRIVATE)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    @Volatile private var issued = preferences.getString("token", null)
    private var retryAt = 0L

    fun token(): String? = issued?.takeIf {
        val expires = it.substringBefore('.').toLongOrNull() ?: return@takeIf false
        expires > System.currentTimeMillis() / 1000
    }

    @Synchronized
    fun renewWhenNeeded(client: OkHttpClient) {
        val now = SystemClock.elapsedRealtime()
        if (token() != null || now < retryAt) return
        retryAt = now + Random.nextLong(600_000L, 1_200_000L)
        scope.launch {
            // После массового открытия расписания запросы подтверждения разойдутся во времени.
            delay(Random.nextLong(1_000L, 20_000L))
            val ticket = runCatching { renew(client) }.getOrNull() ?: return@launch
            issued = ticket
            preferences.edit().putString("token", ticket).apply()
        }
    }

    private fun renew(client: OkHttpClient): String? {
        val direct = client.newBuilder().cache(null).followRedirects(false)
            .followSslRedirects(false).build()
        fun request(path: String, data: String): Request = Request.Builder()
            .url("$base/v2/attestation/$path")
            .post(data.toRequestBody("application/json".toMediaType())).build()

        val challenge = direct.newCall(request("challenge", "{}")).execute().use {
            if (it.code != 200) return null
            JSONObject(it.body.string())
        }
        val nonce = Base64.decode(challenge.getString("challenge"), Base64.DEFAULT)
        val proof = Base64.decode(challenge.getString("proof"), Base64.DEFAULT)
        require(nonce.size == 32 && proof.size == 32)
        val alias = "wc-attest-" + UUID.randomUUID()
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val payload = try {
            val generator = KeyPairGenerator.getInstance("EC", "AndroidKeyStore")
            generator.initialize(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setAttestationChallenge(nonce).build())
            val key = generator.generateKeyPair()
            val signer = Signature.getInstance("SHA256withECDSA").apply {
                initSign(key.private)
                update(proof)
            }
            val chain = keyStore.getCertificateChain(alias)
            require(chain.size in 2..8)
            fun encode(bytes: ByteArray) = Base64.encodeToString(bytes, Base64.NO_WRAP)
            JSONObject().put("package", BuildConfig.APPLICATION_ID)
                .put("challenge", challenge.getString("challenge"))
                .put("signature", encode(signer.sign()))
                .put("chain", JSONArray(chain.map { encode(it.encoded) })).toString()
        } finally {
            keyStore.deleteEntry(alias)
        }

        return direct.newCall(request("complete", payload)).execute().use {
            if (it.code != 204) return null
            it.header(HEADER)?.takeIf(TOKEN::matches)
        }
    }

    companion object {
        const val HEADER = "X-WhensClass-Quota"
        private val TOKEN = Regex("""[0-9]{10}\.[0-9a-f]{32}\.[0-9a-f]{64}""")
    }
}
