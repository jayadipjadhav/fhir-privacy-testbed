package com.google.fhir.gateway.plugin.fhirbench;

import ca.uhn.fhir.context.FhirContext;
import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import com.auth0.jwt.interfaces.Claim;
import com.auth0.jwt.interfaces.DecodedJWT;
import com.google.fhir.gateway.HttpFhirClient;
import com.google.fhir.gateway.interfaces.AccessChecker;
import com.google.fhir.gateway.interfaces.AccessCheckerFactory;
import com.google.fhir.gateway.interfaces.AccessDecision;
import com.google.fhir.gateway.interfaces.PatientFinder;
import com.google.fhir.gateway.interfaces.RequestDetailsReader;
import io.github.open_policy_agent.opa.OPAClient;
import io.github.open_policy_agent.opa.OPAException;
import java.io.IOException;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import javax.inject.Named;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * V3/V4: the gateway as enforcement point, the decision made by an external OPA server (scope.md §5, D-GW-10).
 *
 * <p>Per request the checker sends {@code {"token": {role, purpose, org, scopes}, "request": {resource,
 * interaction, patient}}} (the same input as tests/test_policies.py) to {@code data.fhirbench.authz.decision}
 * through the official OPA Java SDK, and applies the returned {@code {"allow", "obligations"}} exactly as V2 does
 * ({@link FhirbenchAccessChecker.Decision}). The gateway holds no rules and no patient data: those are in OPA
 * (D-POL-1, D-POL-3); it reads only the response parameters of rules.json (restricted label, redaction fields).
 * If OPA fails, the request fails (500, counted as a decision error) rather than being allowed.
 *
 * <p>Configuration: ACCESS_CHECKER=fhirbench-opa, FHIRBENCH_OPA_URL, FHIRBENCH_POLICY_DIR,
 * FHIRBENCH_APPLY_REDACTION (true in V4), FHIRBENCH_OPA_HTTP (pooled | sdk-default; default pooled).
 */
public class FhirbenchOpaAccessChecker implements AccessChecker {

  private static final Logger logger = LoggerFactory.getLogger(FhirbenchOpaAccessChecker.class);

  static final String DECISION_PATH = "fhirbench/authz/decision";

  private final OPAClient opa;
  private final ResponseRules rules;
  private final boolean applyRedaction;
  private final Map<String, Object> token;

  FhirbenchOpaAccessChecker(OPAClient opa, ResponseRules rules, boolean applyRedaction, Map<String, Object> token) {
    this.opa = opa;
    this.rules = rules;
    this.applyRedaction = applyRedaction;
    this.token = token;
  }

  @Override
  public AccessDecision checkAccess(RequestDetailsReader rd) {
    String resource = rd.getResourceName();
    RestOperationTypeEnum op = rd.getRestOperationType();
    String interaction = op == RestOperationTypeEnum.READ ? "read"
        : op == RestOperationTypeEnum.SEARCH_TYPE ? "search" : "other";
    Map<String, Object> request = new LinkedHashMap<>();   // LinkedHashMap: patient may be null
    request.put("resource", resource);
    request.put("interaction", interaction);
    request.put("patient", FhirbenchAccessChecker.patientOf(rd, resource, interaction));
    Map<String, Object> input = new LinkedHashMap<>();
    input.put("token", token);
    input.put("request", request);
    Map<?, ?> out;
    try {
      out = opa.evaluate(DECISION_PATH, input, Map.class);
    } catch (OPAException e) {
      throw new IllegalStateException("OPA decision failed", e);   // fail closed (500)
    }
    if (out == null || !(out.get("allow") instanceof Boolean)) {
      throw new IllegalStateException("OPA returned no decision: " + out);
    }
    if (!(Boolean) out.get("allow")) {
      return new FhirbenchAccessChecker.Decision(PolicyEngine.Result.DENY, rules, applyRedaction);
    }
    Set<String> obligations = new HashSet<>();
    Object o = out.get("obligations");
    if (o instanceof List) {
      for (Object x : (List<?>) o) {
        obligations.add(String.valueOf(x));
      }
    }
    return new FhirbenchAccessChecker.Decision(new PolicyEngine.Result(true, Set.copyOf(obligations)), rules,
        applyRedaction);
  }

  @Named(value = "fhirbench-opa")
  static class Factory implements AccessCheckerFactory {

    private final OPAClient opa;
    private final ResponseRules rules;
    private final boolean applyRedaction;

    public Factory() throws IOException {
      applyRedaction = Boolean.parseBoolean(System.getenv("FHIRBENCH_APPLY_REDACTION"));
      if (!"fhirbench-opa".equals(System.getenv("ACCESS_CHECKER"))) {
        opa = null;   // other variants: on the classpath but unused
        rules = null;
        return;
      }
      String url = System.getenv("FHIRBENCH_OPA_URL");
      String http = System.getenv().getOrDefault("FHIRBENCH_OPA_HTTP", "pooled");
      if ("pooled".equals(http)) {
        opa = new OPAClient(url, new PooledOpaHttpClient());
      } else if ("sdk-default".equals(http)) {
        opa = new OPAClient(url);
      } else {
        throw new IllegalArgumentException("FHIRBENCH_OPA_HTTP must be pooled or sdk-default, not " + http);
      }
      rules = ResponseRules.fromFile(Path.of(System.getenv("FHIRBENCH_POLICY_DIR")));
      logger.warn("fhirbench-opa: decisions from {} ({} transport), redaction {}", url, http,
          applyRedaction ? "on" : "off");
    }

    @Override
    public AccessChecker create(DecodedJWT jwt, HttpFhirClient httpFhirClient, FhirContext fhirContext,
        PatientFinder patientFinder) {
      if (opa == null) {
        throw new IllegalStateException("fhirbench-opa checker selected but not configured");
      }
      Map<String, Object> iua = FhirbenchAccessChecker.Factory.iua(jwt);
      Claim scope = jwt.getClaim("scope");
      List<String> scopes = scope.isMissing() || scope.isNull() ? List.of()
          : Arrays.asList(scope.asString().strip().split("\\s+"));
      Map<String, Object> token = new LinkedHashMap<>();   // values may be null (missing claims match no rule)
      token.put("role", FhirbenchAccessChecker.Factory.code(iua.get("subject_role")));
      token.put("purpose", FhirbenchAccessChecker.Factory.code(iua.get("purpose_of_use")));
      token.put("org", FhirbenchAccessChecker.Factory.str(iua.get("subject_organization_id")));
      token.put("scopes", scopes);
      return new FhirbenchOpaAccessChecker(opa, rules, applyRedaction, token);
    }
  }
}
