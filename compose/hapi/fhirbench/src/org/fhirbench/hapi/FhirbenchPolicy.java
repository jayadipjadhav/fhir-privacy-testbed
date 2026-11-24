package org.fhirbench.hapi;

import ca.uhn.fhir.rest.server.interceptor.auth.IAuthRule;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.IOException;
import java.io.Reader;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * A generated policy (compose/policies/&lt;size&gt;-&lt;complexity&gt;/rules.json, D-POL-5) as HAPI authorization
 * rules, plus the dataset's policy data (patient organisation, opt-out; D-POL-1, D-POL-3), loaded once at startup.
 *
 * <p>Every data-sharing rule, padding included, becomes one {@link FhirbenchRule} in file order, so HAPI's
 * AuthorizationInterceptor walks them exactly as scope.md §6.4 describes. Immutable after construction.
 */
final class FhirbenchPolicy {

  enum Condition {
    SMART_SCOPE,
    RESOURCE_TYPE_ALLOWED,
    SEARCH_HAS_PATIENT,
    PATIENT_IN_TOKEN_ORG,
    PATIENT_NOT_OPTED_OUT
  }

  static final String FILTER_RESTRICTED = "filter-restricted";

  private static FhirbenchPolicy shared;

  private final List<IAuthRule> rules;
  private final Set<String> allowedTypes;
  private final Map<String, String> patientOrg;
  private final Set<String> optout;
  private final String restrictedSystem;
  private final String restrictedCode;
  private final String name;

  FhirbenchPolicy(JsonObject policy, Map<String, String> patientOrg, Set<String> optout) {
    JsonObject params = policy.getAsJsonObject("params");
    this.allowedTypes = Set.copyOf(strings(params.getAsJsonArray("allowed_types")));
    JsonObject label = params.getAsJsonObject("restricted_label");
    this.restrictedSystem = label.get("system").getAsString();
    this.restrictedCode = label.get("code").getAsString();
    this.patientOrg = Map.copyOf(patientOrg);
    this.optout = Set.copyOf(optout);
    this.name = policy.get("size").getAsInt() + "-" + policy.get("complexity").getAsString();
    List<IAuthRule> list = new ArrayList<>();
    for (JsonElement e : policy.getAsJsonArray("rules")) {
      JsonObject r = e.getAsJsonObject();
      EnumSet<Condition> cond = EnumSet.noneOf(Condition.class);
      for (String c : strings(r.getAsJsonArray("conditions"))) {
        cond.add(Condition.valueOf(c.toUpperCase()));
      }
      list.add(new FhirbenchRule(this, r.get("id").getAsString(), r.get("org").getAsString(),
          r.get("purpose").getAsString(), r.get("role").getAsString(), cond,
          strings(r.getAsJsonArray("obligations")).contains(FILTER_RESTRICTED)));
    }
    this.rules = List.copyOf(list);
  }

  /** The policy named by FHIRBENCH_POLICY_DIR and FHIRBENCH_POLICY_DATA_DIR, shared by the V5 interceptors. */
  static synchronized FhirbenchPolicy shared() {
    if (shared == null) {
      try {
        shared = fromFiles(Path.of(env("FHIRBENCH_POLICY_DIR")), Path.of(env("FHIRBENCH_POLICY_DATA_DIR")));
      } catch (IOException e) {
        throw new UncheckedIOException(e);
      }
    }
    return shared;
  }

  static FhirbenchPolicy fromFiles(Path policyDir, Path dataDir) throws IOException {
    Map<String, String> org = new HashMap<>();
    for (Map.Entry<String, JsonElement> e :
        read(dataDir.resolve("patient-org.json")).getAsJsonObject("patients").entrySet()) {
      org.put(e.getKey(), e.getValue().getAsString());
    }
    Set<String> opt = new HashSet<>(strings(read(dataDir.resolve("optout.json")).getAsJsonArray("patient_ids")));
    return new FhirbenchPolicy(read(policyDir.resolve("rules.json")), org, opt);
  }

  List<IAuthRule> rules() {
    return rules;
  }

  String name() {
    return name;
  }

  String restrictedSystem() {
    return restrictedSystem;
  }

  String restrictedCode() {
    return restrictedCode;
  }

  /** One condition of a matching rule (same semantics as policy_ref.decide and the gateway's PolicyEngine). */
  boolean holds(Condition c, Claims claims, Facts f) {
    switch (c) {
      case SMART_SCOPE:
        return scopeCovers(claims.scopes, f.resource, f.interaction);
      case RESOURCE_TYPE_ALLOWED:
        return allowedTypes.contains(f.resource);
      case SEARCH_HAS_PATIENT:
        return !("Observation".equals(f.resource) && "search".equals(f.interaction))
            || (f.patient != null && !f.patient.isEmpty());
      case PATIENT_IN_TOKEN_ORG:
        return f.patient != null && claims.org.equals(patientOrg.get(f.patient));
      case PATIENT_NOT_OPTED_OUT:
        return f.patient == null || !optout.contains(f.patient);
      default:
        throw new IllegalStateException("unknown condition " + c);
    }
  }

  /** SMART v2 (D-KC-11): user/&lt;type or *&gt;.&lt;cruds subset&gt; containing r (read) or s (search). */
  static boolean scopeCovers(Collection<String> scopes, String resource, String interaction) {
    char letter;
    if ("read".equals(interaction)) {
      letter = 'r';
    } else if ("search".equals(interaction)) {
      letter = 's';
    } else {
      return false;
    }
    for (String s : scopes) {
      int slash = s.indexOf('/');
      if (slash < 0 || !s.substring(0, slash).equals("user")) {
        continue;
      }
      String rest = s.substring(slash + 1);
      int dot = rest.indexOf('.');
      String type = dot < 0 ? rest : rest.substring(0, dot);
      String perms = dot < 0 ? "" : rest.substring(dot + 1);
      if ((type.equals(resource) || type.equals("*")) && perms.indexOf(letter) >= 0) {
        return true;
      }
    }
    return false;
  }

  static JsonObject read(Path p) throws IOException {
    try (Reader r = Files.newBufferedReader(p, StandardCharsets.UTF_8)) {
      return JsonParser.parseReader(r).getAsJsonObject();
    }
  }

  private static List<String> strings(JsonArray a) {
    List<String> out = new ArrayList<>(a.size());
    for (JsonElement e : a) {
      out.add(e.getAsString());
    }
    return out;
  }

  static String env(String name) {
    String v = System.getenv(name);
    if (v == null || v.isEmpty()) {
      throw new IllegalStateException(name + " is not set");
    }
    return v;
  }
}
