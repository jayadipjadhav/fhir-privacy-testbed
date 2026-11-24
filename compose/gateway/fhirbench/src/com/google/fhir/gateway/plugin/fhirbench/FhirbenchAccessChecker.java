package com.google.fhir.gateway.plugin.fhirbench;

import ca.uhn.fhir.context.FhirContext;
import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import com.auth0.jwt.interfaces.Claim;
import com.auth0.jwt.interfaces.DecodedJWT;
import com.google.fhir.gateway.HttpFhirClient;
import com.google.fhir.gateway.HttpUtil;
import com.google.fhir.gateway.interfaces.AccessChecker;
import com.google.fhir.gateway.interfaces.AccessCheckerFactory;
import com.google.fhir.gateway.interfaces.AccessDecision;
import com.google.fhir.gateway.interfaces.PatientFinder;
import com.google.fhir.gateway.interfaces.RequestDetailsReader;
import com.google.fhir.gateway.interfaces.RequestMutation;
import java.io.IOException;
import java.io.Reader;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import javax.inject.Named;
import org.apache.http.HttpResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * V2: the inline access checker (scope.md §5). Applies the generated policy (D-POL-5) inside the gateway, with no
 * call outside the JVM. Selected with ACCESS_CHECKER=fhirbench in RUN_MODE=PROD (D-GW-2).
 *
 * <p>Configuration (environment): FHIRBENCH_POLICY_DIR (e.g. /policies/10-medium, holding rules.json),
 * FHIRBENCH_POLICY_DATA_DIR (the dataset's patient-org.json and optout.json), FHIRBENCH_APPLY_REDACTION (true only
 * in V4). The policy loads once, when the gateway starts, and only if ACCESS_CHECKER=fhirbench; with any other
 * checker (V1: permissive) nothing is loaded, so the class costs those variants nothing.
 */
public class FhirbenchAccessChecker implements AccessChecker {

  private static final Logger logger = LoggerFactory.getLogger(FhirbenchAccessChecker.class);

  private final PolicyEngine engine;
  private final boolean applyRedaction;
  private final String role;
  private final String purpose;
  private final String org;
  private final List<String> scopes;

  FhirbenchAccessChecker(PolicyEngine engine, boolean applyRedaction, String role, String purpose, String org,
      List<String> scopes) {
    this.engine = engine;
    this.applyRedaction = applyRedaction;
    this.role = role;
    this.purpose = purpose;
    this.org = org;
    this.scopes = scopes;
  }

  @Override
  public AccessDecision checkAccess(RequestDetailsReader rd) {
    String resource = rd.getResourceName();
    RestOperationTypeEnum op = rd.getRestOperationType();
    String interaction = op == RestOperationTypeEnum.READ ? "read"
        : op == RestOperationTypeEnum.SEARCH_TYPE ? "search" : "other";
    PolicyEngine.Result r = engine.decide(role, purpose, org, scopes, resource, interaction,
        patientOf(rd, resource, interaction));
    return new Decision(r, engine.responseRules(), applyRedaction);
  }

  /** The patient a request is about: the id of a Patient read, or the patient parameter of a search. */
  static String patientOf(RequestDetailsReader rd, String resource, String interaction) {
    if ("read".equals(interaction)) {
      return "Patient".equals(resource) && rd.getId() != null ? rd.getId().getIdPart() : null;
    }
    if ("search".equals(interaction)) {
      Map<String, String[]> params = rd.getParameters();
      String[] v = params == null ? null : params.get("patient");
      if (v == null || v.length == 0 || v[0] == null || v[0].isEmpty()) {
        return null;
      }
      String p = v[0];
      return p.startsWith("Patient/") ? p.substring("Patient/".length()) : p;
    }
    return null;
  }

  /**
   * Allow/deny plus the response obligations; post-processing runs only when something must change. Shared by V2
   * (obligations from PolicyEngine) and V3/V4 (obligations from OPA).
   */
  static final class Decision implements AccessDecision {
    private final PolicyEngine.Result result;
    private final ResponseRules rules;
    private final boolean filter;
    private final boolean redact;

    Decision(PolicyEngine.Result result, ResponseRules rules, boolean applyRedaction) {
      this.result = result;
      this.rules = rules;
      this.filter = result.allow() && result.obligations().contains(PolicyEngine.FILTER_RESTRICTED);
      this.redact = applyRedaction && result.allow() && result.obligations().contains(PolicyEngine.REDACT);
    }

    @Override
    public boolean canAccess() {
      return result.allow();
    }

    @Override
    public RequestMutation getRequestMutation(RequestDetailsReader requestDetailsReader) {
      return null;
    }

    @Override
    public String postProcess(RequestDetailsReader request, HttpResponse response) throws IOException {
      if (!filter && !redact) {
        return null;   // body streamed through unchanged
      }
      try (Reader body = HttpUtil.readerFromEntity(response.getEntity())) {
        return ResponseFilter.apply(body, rules, filter, redact);
      }
    }
  }

  @Named(value = "fhirbench")
  static class Factory implements AccessCheckerFactory {

    private final PolicyEngine engine;
    private final boolean applyRedaction;

    public Factory() throws IOException {
      applyRedaction = Boolean.parseBoolean(System.getenv("FHIRBENCH_APPLY_REDACTION"));
      if (!"fhirbench".equals(System.getenv("ACCESS_CHECKER"))) {
        engine = null;   // V1 and other checkers: the class is on the classpath but unused
        return;
      }
      String dir = System.getenv("FHIRBENCH_POLICY_DIR");
      engine = PolicyEngine.fromFiles(Path.of(dir), Path.of(System.getenv("FHIRBENCH_POLICY_DATA_DIR")));
      logger.warn("fhirbench policy {} loaded: {} rules, redaction {}", engine.policyName(), engine.ruleCount(),
          applyRedaction ? "on" : "off");
    }

    @Override
    public AccessChecker create(DecodedJWT jwt, HttpFhirClient httpFhirClient, FhirContext fhirContext,
        PatientFinder patientFinder) {
      if (engine == null) {
        throw new IllegalStateException("fhirbench checker selected but its policy was not loaded");
      }
      Map<String, Object> iua = iua(jwt);
      Claim scope = jwt.getClaim("scope");
      List<String> scopes = scope.isMissing() || scope.isNull() ? List.of()
          : Arrays.asList(scope.asString().strip().split("\\s+"));
      return new FhirbenchAccessChecker(engine, applyRedaction, code(iua.get("subject_role")),
          code(iua.get("purpose_of_use")), str(iua.get("subject_organization_id")), scopes);
    }

    /** IHE IUA claims under extensions.ihe_iua (D-KC-5); missing claims give nulls, which match no rule. */
    @SuppressWarnings("unchecked")
    static Map<String, Object> iua(DecodedJWT jwt) {
      Claim ext = jwt.getClaim("extensions");
      if (ext.isMissing() || ext.isNull()) {
        return Map.of();
      }
      Object v = ext.asMap().get("ihe_iua");
      return v instanceof Map ? (Map<String, Object>) v : Map.of();
    }

    /** First Coding's code of an IUA array claim, e.g. [{"system": ..., "code": "TREAT"}]. */
    static String code(Object codings) {
      if (codings instanceof List && !((List<?>) codings).isEmpty()) {
        Object first = ((List<?>) codings).get(0);
        if (first instanceof Map) {
          return str(((Map<?, ?>) first).get("code"));
        }
      }
      return null;
    }

    static String str(Object o) {
      return o instanceof String ? (String) o : null;
    }
  }
}
