package com.google.fhir.gateway.plugin.fhirbench;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.IOException;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Evaluates a generated rules.json (D-POL-5) exactly like scripts/policy_json.py, the algorithm V2 and V5 share.
 *
 * <p>The FIRST rule whose org, purpose and role equal the token's is used (padding rules come first, so every one
 * of them is compared: scope.md §6.4); no match denies. Every condition of that rule must hold; then its
 * obligations apply. Policy data (patient organisation, opt-out) is loaded once at startup (D-POL-1, D-POL-3).
 * Not thread-hostile: all state is immutable after construction.
 */
public final class PolicyEngine {

  enum Condition {
    SMART_SCOPE,
    RESOURCE_TYPE_ALLOWED,
    SEARCH_HAS_PATIENT,
    PATIENT_IN_TOKEN_ORG,
    PATIENT_NOT_OPTED_OUT;

    static Condition of(String name) {
      return valueOf(name.toUpperCase());
    }
  }

  /** Obligation names as in rules.json. */
  public static final String REDACT = "redact";

  public static final String FILTER_RESTRICTED = "filter-restricted";

  static final class Rule {
    final String id;
    final String org;
    final String purpose;
    final String role;
    final EnumSet<Condition> conditions;
    final Set<String> obligations;

    Rule(String id, String org, String purpose, String role, EnumSet<Condition> conditions,
        Set<String> obligations) {
      this.id = id;
      this.org = org;
      this.purpose = purpose;
      this.role = role;
      this.conditions = conditions;
      this.obligations = obligations;
    }
  }

  /** The decision for one request. */
  public static final class Result {
    static final Result DENY = new Result(false, Set.of());
    private final boolean allow;
    private final Set<String> obligations;

    Result(boolean allow, Set<String> obligations) {
      this.allow = allow;
      this.obligations = obligations;
    }

    public boolean allow() {
      return allow;
    }

    public Set<String> obligations() {
      return obligations;
    }
  }

  private final List<Rule> rules;
  private final Set<String> allowedTypes;
  private final Map<String, List<String>> redactFields;
  private final String restrictedSystem;
  private final String restrictedCode;
  private final Map<String, String> patientOrg;
  private final Set<String> optout;
  private final String policyName;

  PolicyEngine(JsonObject policy, Map<String, String> patientOrg, Set<String> optout) {
    List<Rule> list = new ArrayList<>();
    for (JsonElement e : policy.getAsJsonArray("rules")) {
      JsonObject r = e.getAsJsonObject();
      EnumSet<Condition> cond = EnumSet.noneOf(Condition.class);
      for (JsonElement c : r.getAsJsonArray("conditions")) {
        cond.add(Condition.of(c.getAsString()));
      }
      list.add(new Rule(r.get("id").getAsString(), r.get("org").getAsString(), r.get("purpose").getAsString(),
          r.get("role").getAsString(), cond, Set.copyOf(strings(r.getAsJsonArray("obligations")))));
    }
    this.rules = List.copyOf(list);
    JsonObject params = policy.getAsJsonObject("params");
    this.allowedTypes = Set.copyOf(strings(params.getAsJsonArray("allowed_types")));
    Map<String, List<String>> rf = new HashMap<>();
    for (Map.Entry<String, JsonElement> e : params.getAsJsonObject("redact_fields").entrySet()) {
      rf.put(e.getKey(), List.copyOf(strings(e.getValue().getAsJsonArray())));
    }
    this.redactFields = Map.copyOf(rf);
    JsonObject label = params.getAsJsonObject("restricted_label");
    this.restrictedSystem = label.get("system").getAsString();
    this.restrictedCode = label.get("code").getAsString();
    this.patientOrg = Map.copyOf(patientOrg);
    this.optout = Set.copyOf(optout);
    this.policyName = policy.get("size").getAsInt() + "-" + policy.get("complexity").getAsString();
  }

  /** Loads policyDir/rules.json and the dataset's policy data (data/policy/&lt;ds&gt;/{patient-org,optout}.json). */
  public static PolicyEngine fromFiles(Path policyDir, Path dataDir) throws IOException {
    JsonObject policy = read(policyDir.resolve("rules.json"));
    Map<String, String> org = new HashMap<>();
    for (Map.Entry<String, JsonElement> e :
        read(dataDir.resolve("patient-org.json")).getAsJsonObject("patients").entrySet()) {
      org.put(e.getKey(), e.getValue().getAsString());
    }
    Set<String> opt = new HashSet<>(strings(read(dataDir.resolve("optout.json")).getAsJsonArray("patient_ids")));
    return new PolicyEngine(policy, org, opt);
  }

  /** The access decision; request facts as in policy_ref.Request (interaction "read" or "search"). */
  public Result decide(String role, String purpose, String org, Collection<String> scopes, String resource,
      String interaction, String patient) {
    for (Rule rule : rules) {
      if (!rule.org.equals(org) || !rule.purpose.equals(purpose) || !rule.role.equals(role)) {
        continue;
      }
      for (Condition c : rule.conditions) {
        if (!holds(c, org, scopes, resource, interaction, patient)) {
          return Result.DENY;
        }
      }
      if (rule.obligations.isEmpty()) {
        return new Result(true, Set.of());
      }
      Set<String> obl = new HashSet<>(rule.obligations);
      if (!"Observation".equals(resource)) {
        obl.remove(FILTER_RESTRICTED);
      }
      return new Result(true, Collections.unmodifiableSet(obl));
    }
    return Result.DENY;
  }

  private boolean holds(Condition c, String org, Collection<String> scopes, String resource, String interaction,
      String patient) {
    switch (c) {
      case SMART_SCOPE:
        return scopeCovers(scopes, resource, interaction);
      case RESOURCE_TYPE_ALLOWED:
        return allowedTypes.contains(resource);
      case SEARCH_HAS_PATIENT:
        return !("Observation".equals(resource) && "search".equals(interaction))
            || (patient != null && !patient.isEmpty());
      case PATIENT_IN_TOKEN_ORG:
        return patient != null && org.equals(patientOrg.get(patient));
      case PATIENT_NOT_OPTED_OUT:
        return patient == null || !optout.contains(patient);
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

  public List<String> redactFields(String resourceType) {
    return redactFields.getOrDefault(resourceType, List.of());
  }

  public String restrictedSystem() {
    return restrictedSystem;
  }

  public String restrictedCode() {
    return restrictedCode;
  }

  public String policyName() {
    return policyName;
  }

  public int ruleCount() {
    return rules.size();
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
}
