package com.google.fhir.gateway.plugin.fhirbench;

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
import java.util.TreeSet;

/**
 * Build-time check (D-POL-5): the Java engine must give the reference's outcome for every exported case and every
 * generated policy. Run by compose/gateway/Dockerfile; a mismatch fails the image build.
 *
 * <p>Usage: PolicyCasesCheck &lt;policy-cases.json&gt; &lt;policies dir&gt;
 */
public final class PolicyCasesCheck {

  public static void main(String[] args) throws Exception {
    JsonObject file = PolicyEngine.read(Path.of(args[0]));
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
    List<String> failures = new ArrayList<>();
    for (Map.Entry<String, JsonElement> p : file.getAsJsonObject("expected").entrySet()) {
      PolicyEngine engine =
          new PolicyEngine(PolicyEngine.read(policies.resolve(p.getKey()).resolve("rules.json")), org, optout);
      JsonArray expected = p.getValue().getAsJsonArray();
      for (int i = 0; i < cases.size(); i++) {
        JsonObject c = cases.get(i).getAsJsonObject();
        JsonObject t = c.getAsJsonObject("token");
        JsonObject r = c.getAsJsonObject("request");
        List<String> scopes = new ArrayList<>();
        for (JsonElement s : t.getAsJsonArray("scopes")) {
          scopes.add(s.getAsString());
        }
        PolicyEngine.Result got = engine.decide(t.get("role").getAsString(), t.get("purpose").getAsString(),
            t.get("org").getAsString(), scopes, r.get("resource").getAsString(), r.get("interaction").getAsString(),
            r.get("patient").isJsonNull() ? null : r.get("patient").getAsString());
        JsonArray exp = expected.get(i).getAsJsonArray();
        boolean expAllow = exp.get(0).getAsBoolean();
        Set<String> expObl = new TreeSet<>();
        for (JsonElement o : exp.get(1).getAsJsonArray()) {
          expObl.add(o.getAsString());
        }
        Set<String> gotObl = got.allow() ? new TreeSet<>(got.obligations()) : new TreeSet<>();
        if (got.allow() != expAllow || !gotObl.equals(expObl)) {
          failures.add(p.getKey() + " case " + i + ": expected " + expAllow + expObl + ", got " + got.allow() + gotObl
              + " for " + c);
        }
        checked++;
      }
    }
    if (!failures.isEmpty()) {
      failures.stream().limit(20).forEach(System.err::println);
      System.err.println("PolicyCasesCheck FAILED: " + failures.size() + " of " + checked);
      System.exit(1);
    }
    System.out.println("PolicyCasesCheck OK: " + checked + " decisions match the reference");
  }

  private PolicyCasesCheck() {}
}
