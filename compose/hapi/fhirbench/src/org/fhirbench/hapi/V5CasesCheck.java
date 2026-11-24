package org.fhirbench.hapi;

import ca.uhn.fhir.interceptor.api.Pointcut;
import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import ca.uhn.fhir.rest.api.server.SystemRequestDetails;
import ca.uhn.fhir.rest.server.interceptor.auth.AuthorizationInterceptor.Verdict;
import ca.uhn.fhir.rest.server.interceptor.auth.PolicyEnum;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Observation;
import org.hl7.fhir.r4.model.Patient;
import org.hl7.fhir.r4.model.Reference;

/**
 * Build-time check (D-POL-5, D-V5-1): HAPI's own AuthorizationInterceptor with the V5 rules must give the reference's
 * outcome for every exported case (compose/gateway/fhirbench/policy-cases.json) and every generated policy, or the
 * HAPI image is not built. Runs against the jars of the pinned HAPI war.
 *
 * <ul>
 *   <li>Incoming: allow/deny and the filter-restricted obligation equal policy_ref (V5 does not redact).
 *   <li>Outgoing: for an allowed request about a patient, a returned resource of that patient is allowed; for a
 *       clinician at medium/high, one of another organisation's patient is denied (the per-resource re-check).
 * </ul>
 *
 * <p>Usage: V5CasesCheck &lt;policy-cases.json&gt; &lt;policies dir&gt;
 */
public final class V5CasesCheck {

  public static void main(String[] args) throws Exception {
    JsonObject file = FhirbenchPolicy.read(Path.of(args[0]));
    Path policies = Path.of(args[1]);
    JsonObject data = file.getAsJsonObject("data");
    Map<String, String> org = new HashMap<>();
    for (Map.Entry<String, JsonElement> e : data.getAsJsonObject("patient_org").entrySet()) {
      org.put(e.getKey(), e.getValue().getAsString());
    }
    Set<String> optout = new HashSet<>();
    for (JsonElement e : data.getAsJsonArray("optout")) {
      optout.add(e.getAsString());
    }
    JsonArray cases = file.getAsJsonArray("cases");
    int checked = 0;
    int outgoing = 0;
    List<String> failures = new ArrayList<>();
    for (Map.Entry<String, JsonElement> p : file.getAsJsonObject("expected").entrySet()) {
      FhirbenchPolicy policy =
          new FhirbenchPolicy(FhirbenchPolicy.read(policies.resolve(p.getKey()).resolve("rules.json")), org, optout);
      FhirbenchAuthorizationInterceptor authz = new FhirbenchAuthorizationInterceptor(policy, null);
      boolean byOrg = !p.getKey().endsWith("-low");
      JsonArray expected = p.getValue().getAsJsonArray();
      for (int i = 0; i < cases.size(); i++) {
        JsonObject c = cases.get(i).getAsJsonObject();
        JsonObject t = c.getAsJsonObject("token");
        JsonObject r = c.getAsJsonObject("request");
        List<String> scopes = new ArrayList<>();
        for (JsonElement s : t.getAsJsonArray("scopes")) {
          scopes.add(s.getAsString());
        }
        Claims claims = new Claims(t.get("role").getAsString(), t.get("purpose").getAsString(),
            t.get("org").getAsString(), scopes);
        String resource = r.get("resource").getAsString();
        String interaction = r.get("interaction").getAsString();
        String patient = r.get("patient").isJsonNull() ? null : r.get("patient").getAsString();
        RestOperationTypeEnum op = "read".equals(interaction) ? RestOperationTypeEnum.READ
            : RestOperationTypeEnum.SEARCH_TYPE;

        SystemRequestDetails rd = request(op, resource, claims);
        rd.getUserData().put(Facts.KEY, new Facts(resource, interaction, patient));
        Verdict v = authz.applyRulesAndReturnDecision(op, rd, null, null, null,
            Pointcut.SERVER_INCOMING_REQUEST_PRE_HANDLED);
        boolean allow = v.getDecision() == PolicyEnum.ALLOW;
        boolean filter = Boolean.TRUE.equals(rd.getUserData().get(FhirbenchAuthorizationInterceptor.FILTER_KEY));
        JsonArray exp = expected.get(i).getAsJsonArray();
        boolean expAllow = exp.get(0).getAsBoolean();
        boolean expFilter = false;
        for (JsonElement o : exp.get(1).getAsJsonArray()) {
          expFilter |= FhirbenchPolicy.FILTER_RESTRICTED.equals(o.getAsString());
        }
        if (allow != expAllow || filter != (expAllow && expFilter)) {
          failures.add(p.getKey() + " case " + i + ": expected " + expAllow + "/filter=" + expFilter + ", got "
              + allow + "/filter=" + filter + " for " + c);
        }
        checked++;

        if (allow && patient != null && ("Patient".equals(resource) || "Observation".equals(resource))) {
          outgoing += check(failures, authz, op, resource, claims, patient, PolicyEnum.ALLOW, p.getKey(), i);
          String other = otherOrgPatient(org, optout, claims.org);
          if (byOrg && "clinician".equals(claims.role) && other != null) {
            outgoing += check(failures, authz, op, resource, claims, other, PolicyEnum.DENY, p.getKey(), i);
          }
        }
      }
    }
    if (!failures.isEmpty()) {
      failures.stream().limit(20).forEach(System.err::println);
      System.err.println("V5CasesCheck FAILED: " + failures.size() + " of " + (checked + outgoing));
      System.exit(1);
    }
    System.out.println("V5CasesCheck OK: " + checked + " decisions match the reference, " + outgoing
        + " returned-resource checks as expected");
  }

  private static int check(List<String> failures, FhirbenchAuthorizationInterceptor authz, RestOperationTypeEnum op,
      String resource, Claims claims, String patient, PolicyEnum want, String policy, int i) {
    SystemRequestDetails rd = request(op, resource, claims);
    IBaseResource out;
    if ("Patient".equals(resource)) {
      out = new Patient().setId("Patient/" + patient);
    } else {
      out = new Observation().setSubject(new Reference("Patient/" + patient)).setId("Observation/o1");
    }
    Verdict v = authz.applyRulesAndReturnDecision(op, rd, null, null, out, Pointcut.STORAGE_PRESHOW_RESOURCES);
    if (v.getDecision() != want) {
      failures.add(policy + " case " + i + ": returned " + resource + " of patient " + patient + " gave "
          + v.getDecision() + ", expected " + want);
    }
    return 1;
  }

  private static SystemRequestDetails request(RestOperationTypeEnum op, String resource, Claims claims) {
    SystemRequestDetails rd = new SystemRequestDetails();
    rd.setRestOperationType(op);
    rd.setResourceName(resource);
    rd.getUserData().put(Claims.KEY, claims);
    return rd;
  }

  private static String otherOrgPatient(Map<String, String> org, Set<String> optout, String tokenOrg) {
    return org.entrySet().stream().filter(e -> !e.getValue().equals(tokenOrg) && !optout.contains(e.getKey()))
        .map(Map.Entry::getKey).sorted().findFirst().orElse(null);
  }

  private V5CasesCheck() {}
}
