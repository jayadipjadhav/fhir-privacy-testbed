package org.fhirbench.hapi;

import ca.uhn.fhir.rest.server.exceptions.AuthenticationException;
import com.auth0.jwt.JWT;
import com.auth0.jwt.JWTVerifier;
import com.auth0.jwt.algorithms.Algorithm;
import com.auth0.jwt.exceptions.JWTDecodeException;
import com.auth0.jwt.exceptions.JWTVerificationException;
import com.auth0.jwt.interfaces.DecodedJWT;
import com.google.gson.JsonParser;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.X509EncodedKeySpec;
import java.time.Duration;
import java.util.Base64;

/**
 * Token verification (R1) as the gateway does it (TokenVerifier at 54721bc, D-GW-1): the same library (auth0
 * java-jwt 4.5.0), RS256 only, the realm's public key fetched once from the issuer URL at startup, the issuer checked,
 * and a JWTVerifier built once and reused (it is thread-safe). Any failure is a 401 (AuthenticationException), which
 * HAPI 8.12 logs itself like any interceptor denial (D-V5-1), so nothing is logged here.
 */
final class TokenCheck {

  private static final String BEARER = "Bearer ";
  private static final String ALGORITHM = "RS256";

  private final String issuer;
  private final JWTVerifier verifier;

  TokenCheck(String issuer, RSAPublicKey key) {
    this.issuer = issuer;
    this.verifier = JWT.require(Algorithm.RSA256(key, null)).withIssuer(issuer).build();
  }

  /** TOKEN_ISSUER (the Keycloak realm URL, as for the gateway); its JSON carries the realm's public_key. */
  static TokenCheck fromEnv() {
    String issuer = FhirbenchPolicy.env("TOKEN_ISSUER");
    try {
      HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
      HttpResponse<String> r = http.send(HttpRequest.newBuilder(URI.create(issuer)).timeout(Duration.ofSeconds(10))
          .GET().build(), HttpResponse.BodyHandlers.ofString());
      if (r.statusCode() != 200) {
        throw new IllegalStateException("token issuer " + issuer + " returned HTTP " + r.statusCode());
      }
      String key = JsonParser.parseString(r.body()).getAsJsonObject().get("public_key").getAsString();
      RSAPublicKey pub = (RSAPublicKey) KeyFactory.getInstance("RSA")
          .generatePublic(new X509EncodedKeySpec(Base64.getDecoder().decode(key)));
      return new TokenCheck(issuer, pub);
    } catch (IOException | GeneralSecurityException e) {
      throw new IllegalStateException("cannot load the public key of token issuer " + issuer, e);
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
      throw new IllegalStateException(e);
    }
  }

  Claims verify(String authHeader) {
    if (authHeader == null || !authHeader.startsWith(BEARER)) {
      throw fail("Authorization header is not a valid Bearer token!");
    }
    DecodedJWT jwt;
    try {
      jwt = JWT.decode(authHeader.substring(BEARER.length()));
    } catch (JWTDecodeException e) {
      throw fail("Failed to decode JWT: " + e.getMessage());
    }
    if (!issuer.equals(jwt.getIssuer())) {
      throw fail("The token issuer " + jwt.getIssuer() + " does not match the expected token issuer");
    }
    if (!ALGORITHM.equals(jwt.getAlgorithm())) {
      throw fail("Only " + ALGORITHM + " signing algorithm is supported, got " + jwt.getAlgorithm());
    }
    try {
      return Claims.from(verifier.verify(jwt));
    } catch (JWTVerificationException e) {
      throw fail("JWT verification failed with error: " + e.getMessage());
    }
  }

  private static AuthenticationException fail(String message) {
    return new AuthenticationException(message);
  }
}
