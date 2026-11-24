package com.google.fhir.gateway.plugin.fhirbench;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.Reader;
import java.util.Iterator;
import java.util.List;

/**
 * Post-processing obligations on a FHIR JSON response (D-POL-5), shared by the gateway variants.
 *
 * <ul>
 *   <li>{@code filter-restricted}: drop Bundle entries whose resource carries the restricted label in
 *       meta.security (D-DATA-8), for researcher Observation searches at high complexity.
 *   <li>{@code redact} (V4 only, R10): remove the configured top-level fields from each Patient / Observation, and
 *       tag every resource that lost a field with the REDACTED coding in meta.security (scope.md §6.1, D-POL-7).
 * </ul>
 *
 * <p>The response is parsed once with Gson and written back unchanged apart from the removed elements; Gson keeps
 * the original field order and number text. Bundle.total is left as HAPI reported it (the number of matches
 * before filtering).
 */
final class ResponseFilter {

  private ResponseFilter() {}

  /** Applies the obligations and returns the new body. */
  static String apply(Reader body, ResponseRules rules, boolean filterRestricted, boolean redact) {
    JsonObject root = JsonParser.parseReader(body).getAsJsonObject();
    if ("Bundle".equals(type(root))) {
      JsonArray entries = root.getAsJsonArray("entry");
      if (entries != null) {
        Iterator<JsonElement> it = entries.iterator();
        while (it.hasNext()) {
          JsonObject entry = it.next().getAsJsonObject();
          JsonObject res = entry.getAsJsonObject("resource");
          if (res == null) {
            continue;
          }
          if (filterRestricted && isRestricted(res, rules)) {
            it.remove();
          } else if (redact) {
            redact(res, rules);
          }
        }
      }
    } else if (redact) {
      redact(root, rules);
    }
    return root.toString();
  }

  static boolean isRestricted(JsonObject res, ResponseRules rules) {
    JsonObject meta = res.getAsJsonObject("meta");
    JsonArray security = meta == null ? null : meta.getAsJsonArray("security");
    if (security == null) {
      return false;
    }
    for (JsonElement e : security) {
      JsonObject c = e.getAsJsonObject();
      if (c.has("system") && c.has("code")
          && rules.restrictedSystem().equals(c.get("system").getAsString())
          && rules.restrictedCode().equals(c.get("code").getAsString())) {
        return true;
      }
    }
    return false;
  }

  private static void redact(JsonObject res, ResponseRules rules) {
    boolean removed = false;
    for (String f : rules.redactFields(type(res))) {
      removed |= res.remove(f) != null;
    }
    if (removed) {
      JsonObject meta = res.getAsJsonObject("meta");
      if (meta == null) {
        meta = new JsonObject();
        res.add("meta", meta);
      }
      JsonArray security = meta.getAsJsonArray("security");
      if (security == null) {
        security = new JsonArray();
        meta.add("security", security);
      }
      security.add(rules.redactedLabel());
    }
  }

  private static String type(JsonObject res) {
    JsonElement t = res.get("resourceType");
    return t == null ? null : t.getAsString();
  }
}
