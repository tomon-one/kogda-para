package whensclass.attestation

import com.android.keyattestation.verifier.*
import com.android.keyattestation.verifier.challengecheckers.ChallengeMatcher
import com.google.protobuf.ByteString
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

fun main(args: Array<String>) {
    require(args.size == 2 && args[1].matches(Regex("[0-9a-f]{64}")))
    val minimumBuild = when (args[0]) {
        "ru.whensclass" -> 16
        "ru.whensclass.tested" -> 1613
        else -> error("Неизвестный пакет")
    }
    val expected = AttestationApplicationId(
        setOf(AttestationPackageInfo(args[0], minimumBuild.toBigInteger())),
        setOf(ByteString.copyFrom(java.util.HexFormat.of().parseHex(args[1]))))
    val reader = System.`in`.bufferedReader()
    fun readBytes() = Base64.getDecoder().decode(requireNotNull(reader.readLine()))
    val challenge = readBytes()
    val proof = readBytes()
    require(challenge.size == 32 && proof.size == 32 && !proof.contentEquals(challenge))
    val signature = readBytes()
    val factory = CertificateFactory.getInstance("X.509")
    val chain = reader.lineSequence().take(17).map {
        factory.generateCertificate(Base64.getDecoder().decode(it).inputStream()) as X509Certificate
    }.toList()
    require(chain.size in 2..16)
    val key = verifyInstallation(chain, challenge, expected, ::getGoogleRevocationStatusFromWeb) { Instant.now() }
    check(checkPossession(key, proof, signature)) { "Подпись одноразового запроса не совпала" }
}
