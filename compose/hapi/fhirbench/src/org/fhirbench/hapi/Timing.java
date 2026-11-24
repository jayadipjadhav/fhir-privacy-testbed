package org.fhirbench.hapi;

import ca.uhn.fhir.rest.api.server.RequestDetails;
import java.util.Locale;

/**
 * Per-request component times for the Server-Timing header (D-GW-9), measured inside HAPI for V5:
 * <ul>
 *   <li>tok: token verification (R1);
 *   <li>dec: the access decision on the incoming request (one pass over the rule list);
 *   <li>chk: the re-checks of every resource HAPI returns (one pass over the rule list each); desc = number of passes;
 *   <li>post: label filtering by the ConsentInterceptor (high complexity, researchers), as in the gateway's post.
 * </ul>
 * There is no "up": V5 makes no upstream call. Durations in ms; a component that did not run is omitted.
 */
final class Timing {

  static final String HEADER = "Server-Timing";
  private static final String KEY = Timing.class.getName();

  long tok = -1;
  long dec = -1;
  long chk = -1;
  int checks;
  long post = -1;

  static Timing of(RequestDetails rd) {
    return (Timing) rd.getUserData().computeIfAbsent(KEY, k -> new Timing());
  }

  static Timing peek(RequestDetails rd) {
    return rd == null ? null : (Timing) rd.getUserData().get(KEY);
  }

  static long add(long total, long nanos) {
    return total < 0 ? nanos : total + nanos;
  }

  String header() {
    StringBuilder b = new StringBuilder();
    append(b, "tok", tok, null);
    append(b, "dec", dec, null);
    append(b, "chk", chk, Integer.toString(checks));
    append(b, "post", post, null);
    return b.toString();
  }

  private static void append(StringBuilder b, String name, long nanos, String desc) {
    if (nanos < 0) {
      return;
    }
    if (b.length() > 0) {
      b.append(", ");
    }
    b.append(name).append(";dur=").append(String.format(Locale.ROOT, "%.3f", nanos / 1e6));
    if (desc != null) {
      b.append(";desc=\"").append(desc).append('"');
    }
  }
}
