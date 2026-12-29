package ru.whensclass.data

import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64
import okhttp3.Request
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import ru.whensclass.BuildConfig

class AttestationSessionTest {
    @Test
    fun screenTickOnlyRetriesAfterRateLimit() {
        val backoff = AttestationBackoff()
        assertNull(backoff.begin(0, retryOnly = true))
        assertEquals(AttestationBackoff.Attempt.START, backoff.begin(0, retryOnly = false))
        assertNull(backoff.begin(599_999, retryOnly = false))
        assertNull(backoff.begin(1_200_000, retryOnly = true))
        assertEquals(AttestationBackoff.Attempt.START, backoff.begin(1_200_000, retryOnly = false))
    }

    @Test
    fun rateLimitAllowsOneRetrySharedByScreenAndDataRequests() {
        for (tickFirst in listOf(true, false)) {
            val backoff = AttestationBackoff()
            val initial = checkNotNull(backoff.begin(0, retryOnly = false))
            assertTrue(initial.delayMillis(fromScreenTick = false) in 1_000L until 20_000L)
            backoff.limited(1_000, initial)
            assertNull(backoff.begin(60_999, retryOnly = tickFirst))
            val retry = checkNotNull(backoff.begin(1_741_000, retryOnly = tickFirst))
            assertEquals(AttestationBackoff.Attempt.RETRY, retry)
            val delay = retry.delayMillis(fromScreenTick = tickFirst)
            if (tickFirst) assertEquals(0L, delay) else assertTrue(delay in 1_000L until 120_000L)
            assertNull(backoff.begin(1_741_000, retryOnly = !tickFirst))
            backoff.limited(1_742_000, retry)
            assertNull(backoff.begin(3_541_999, retryOnly = false))
            assertNull(backoff.begin(3_542_000, retryOnly = true))
            assertEquals(AttestationBackoff.Attempt.START, backoff.begin(3_542_000, retryOnly = false))
        }
    }

    @Test
    fun everyNetworkRequestGetsItsOwnSignature() {
        val key = KeyPairGenerator.getInstance("EC").apply {
            initialize(ECGenParameterSpec("secp256r1"))
        }.generateKeyPair()
        val url = "${BuildConfig.API_ORIGIN}/v2/home/demo?kind=group&days=7&name=%D0%91%20A"
        val request = Request.Builder().url(url).header("If-None-Match", "etag").build()
        val nonces = mutableSetOf<String>()
        repeat(24) {
            val signed = AttestationSession.signRequest(request, "ticket", key.private)
            assertEquals("ticket", signed.header("X-WhensClass-Quota"))
            assertEquals("etag", signed.header("If-None-Match"))
            val (time, nonce, value) = signed.header("X-WhensClass-Proof")!!.split('.')
            assertTrue(nonce.matches(Regex("[a-f0-9]{32}")) && nonces.add(nonce))
            val raw = Base64.getDecoder().decode(value)
            assertEquals(64, raw.size)
            val valid = Signature.getInstance("SHA256withECDSAinP1363Format").run {
                initVerify(key.public)
                update("GET\n$url\nticket\n$time\n$nonce".toByteArray())
                verify(raw)
            }
            assertTrue(valid)
        }
    }
}
