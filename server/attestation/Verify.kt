package whensclass.attestation

import com.android.keyattestation.verifier.*
import com.android.keyattestation.verifier.challengecheckers.ChallengeMatcher
import com.google.protobuf.ByteString
import java.security.GeneralSecurityException
import java.security.PublicKey
import java.security.Signature
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.time.Instant
import java.util.Base64

internal fun verifyInstallation(
    certificates: List<X509Certificate>, challenge: ByteArray, expected: AttestationApplicationId,
    revoked: () -> Set<String>, clock: InstantSource
): PublicKey {
    val verifier = Verifier(GoogleTrustAnchors, revoked, clock, expected,
        constraintConfig { attestationApplicationId { AttestationApplicationIdConstraint.STRICT } })
    val result = verifier.verify(certificates, ChallengeMatcher(ByteString.copyFrom(challenge)))
    check(result is VerificationResult.Success) { result.javaClass.simpleName }
    check(result.securityLevel in setOf(SecurityLevel.TRUSTED_ENVIRONMENT, SecurityLevel.STRONG_BOX))
    check(result.deviceLocked && result.verifiedBootState == VerifiedBootState.VERIFIED)
    return result.publicKey
}

internal fun checkPossession(publicKey: PublicKey, proof: ByteArray, signature: ByteArray): Boolean =
    Signature.getInstance("SHA256withECDSA").run {
        initVerify(publicKey)
        update(proof)
        verify(signature)
    }

private fun verify(fields: List<String>, signer: ByteString): String {
    require(fields.size in 6..20)
    val minimumBuild = when (fields[0]) {
        "ru.whensclass" -> 16
        "ru.whensclass.tested" -> 1613
        else -> error("Неизвестный пакет")
    }
    val expected = AttestationApplicationId(
        setOf(AttestationPackageInfo(fields[0], minimumBuild.toBigInteger())), setOf(signer))
    val decoder = Base64.getDecoder()
    val challenge = decoder.decode(fields[1])
    val proof = decoder.decode(fields[2])
    require(challenge.size == 32 && proof.size == 32 && !proof.contentEquals(challenge))
    val signature = decoder.decode(fields[3])
    val factory = CertificateFactory.getInstance("X.509")
    val chain = fields.drop(4).map {
        factory.generateCertificate(decoder.decode(it).inputStream()) as X509Certificate
    }
    val key = verifyInstallation(chain, challenge, expected, ::getGoogleRevocationStatusFromWeb) { Instant.now() }
    check(checkPossession(key, proof, signature)) { "Подпись одноразового запроса не совпала" }
    // Возвращаем именно ключ, подтверждённый верификатором.
    return Base64.getEncoder().encodeToString(key.encoded)
}

fun main(args: Array<String>) {
    require(args.size == 2 && args[1].matches(Regex("[0-9a-f]{64}")))
    val signer = ByteString.copyFrom(java.util.HexFormat.of().parseHex(args[1]))
    val reader = System.`in`.bufferedReader()
    if (args[0] != "--worker") {
        println(verify(listOf(args[0]) + reader.lineSequence().take(20).toList(), signer))
        return
    }
    for (line in reader.lineSequence()) {
        val fields = line.split(' ')
        val result = try {
            verify(fields, signer)
        } catch (_: GeneralSecurityException) {
            "deny"
        } catch (_: IllegalArgumentException) {
            "deny"
        } catch (_: IllegalStateException) {
            "deny"
        }
        println("${fields[1]} $result")
        System.out.flush()
    }
}
