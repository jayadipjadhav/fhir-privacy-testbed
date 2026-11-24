package com.google.fhir.gateway.plugin.fhirbench;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * How the response obligations are applied (D-POL-5 {@code params} of rules.json): the restricted label that
 * {@code filter-restricted} looks for, the fields {@code redact} removes per resource type (R10), and the tag it adds
 * to each resource it removed something from (v3-ObservationValue REDACTED, scope.md §6.1, D-POL-7).
 *
 * <p>Shared by every gateway variant: V2 gets the obligations from {@link PolicyEngine}, V3/V4 from OPA, and both
 * apply them with these same parameters through {@link ResponseFilter}. Immutable.
 */
final class ResponseRules {

  private final Map<String, List<String>> redactFields;
  private final String restrictedSystem;
  private final String restrictedCode;
  private final JsonObject redactedLabel;

  private ResponseRules(Map<String, List<String>> redactFields, String restrictedSystem, String restrictedCode,
      JsonObject redactedLabel) {
    this.redactFields = redactFields;
    this.restrictedSystem = restrictedSystem;
    this.restrictedCode = restrictedCode;
    this.redactedLabel = redactedLabel;
  }

  /** From the {@code params} object of a parsed rules.json. */
  static ResponseRules fromPolicy(JsonObject policy) {
    JsonObject params = policy.getAsJsonObject("params");
    Map<String, List<String>> rf = new HashMap<>();
    for (Map.Entry<String, JsonElement> e : params.getAsJsonObject("redact_fields").entrySet()) {
      List<String> fields = new ArrayList<>();
      for (JsonElement f : e.getValue().getAsJsonArray()) {
        fields.add(f.getAsString());
      }
      rf.put(e.getKey(), List.copyOf(fields));
    }
    JsonObject label = params.getAsJsonObject("restricted_label");
    JsonObject redacted = params.getAsJsonObject("redacted_label");
    if (redacted == null || !redacted.has("system") || !redacted.has("code")) {
      throw new IllegalArgumentException("rules.json params.redacted_label missing (regenerate the policies)");
    }
    return new ResponseRules(Map.copyOf(rf), label.get("system").getAsString(), label.get("code").getAsString(),
        redacted.deepCopy());
  }

  /** Reads only the parameters of policyDir/rules.json (V3/V4 load no rules and no patient data in the gateway). */
  static ResponseRules fromFile(Path policyDir) throws IOException {
    return fromPolicy(PolicyEngine.read(policyDir.resolve("rules.json")));
  }

  List<String> redactFields(String resourceType) {
    return redactFields.getOrDefault(resourceType, List.of());
  }

  String restrictedSystem() {
    return restrictedSystem;
  }

  String restrictedCode() {
    return restrictedCode;
  }

  /** A fresh copy of the REDACTED coding, for meta.security. */
  JsonObject redactedLabel() {
    return redactedLabel.deepCopy();
  }
}
