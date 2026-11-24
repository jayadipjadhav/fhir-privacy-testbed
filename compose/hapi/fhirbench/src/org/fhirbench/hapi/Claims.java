package org.fhirbench.hapi;

import ca.uhn.fhir.rest.api.server.RequestDetails;
import com.auth0.jwt.interfaces.Claim;
import com.auth0.jwt.interfaces.DecodedJWT;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

/**
 * The token attributes the policy reads (IHE IUA claims under extensions.ihe_iua, D-KC-5; SMART v2 scopes, D-KC-11),
 * extracted exactly as the gateway's V2 checker does. Kept in the request's user data once the token is verified.
 */
final class Claims {

  static final String KEY = Claims.class.getName();

  final String role;
  final String purpose;
  final String org;
  final List<String> scopes;

  Claims(String role, String purpose, String org, List<String> scopes) {
    this.role = role;
    this.purpose = purpose;
    this.org = org;
    this.scopes = List.copyOf(scopes);
  }

  /** The verified claims of this request, or null before token verification. */
  static Claims of(RequestDetails rd) {
    return (Claims) rd.getUserData().get(KEY);
  }

  static Claims from(DecodedJWT jwt) {
    Map<String, Object> iua = iua(jwt);
    Claim scope = jwt.getClaim("scope");
    List<String> scopes = scope.isMissing() || scope.isNull() ? List.of()
        : Arrays.asList(scope.asString().strip().split("\\s+"));
    return new Claims(code(iua.get("subject_role")), code(iua.get("purpose_of_use")),
        str(iua.get("subject_organization_id")), scopes);
  }

  /** Missing claims give nulls, which match no rule. */
  @SuppressWarnings("unchecked")
  private static Map<String, Object> iua(DecodedJWT jwt) {
    Claim ext = jwt.getClaim("extensions");
    if (ext.isMissing() || ext.isNull()) {
      return Map.of();
    }
    Object v = ext.asMap().get("ihe_iua");
    return v instanceof Map ? (Map<String, Object>) v : Map.of();
  }

  /** First Coding's code of an IUA array claim, e.g. [{"system": ..., "code": "TREAT"}]. */
  private static String code(Object codings) {
    if (codings instanceof List && !((List<?>) codings).isEmpty()) {
      Object first = ((List<?>) codings).get(0);
      if (first instanceof Map) {
        return str(((Map<?, ?>) first).get("code"));
      }
    }
    return null;
  }

  private static String str(Object o) {
    return o instanceof String ? (String) o : null;
  }
}
