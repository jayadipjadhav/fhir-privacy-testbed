package com.google.fhir.gateway.plugin.fhirbench;

import io.github.open_policy_agent.opa.openapi.utils.HTTPClient;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * HTTP transport for the OPA Java SDK with ONE shared, keep-alive HTTP/1.1 client (D-GW-10).
 *
 * <p>The SDK's default transport ({@code io.github.open_policy_agent.opa.utils.OPAHTTPClient}, 2.2.0) calls
 * {@code HttpClient.newHttpClient()} for every request: a new connection pool, selector thread and TCP connection
 * per decision, and the JDK default HTTP/2 tries an h2c upgrade on each new connection. That cost belongs to the
 * transport, not to externalising the decision, so V3/V4 plug this class in through the SDK's documented
 * {@code OPAClient(String, HTTPClient)} constructor. The request handling copies {@code OPAHTTPClient}: the SDK
 * URL-encodes the policy path, and OPA needs the slashes back. The default transport stays selectable
 * (FHIRBENCH_OPA_HTTP=sdk-default) so the pilot can measure what it would cost.
 */
final class PooledOpaHttpClient implements HTTPClient {

  private static final Duration REQUEST_TIMEOUT = Duration.ofSeconds(10);

  private final HttpClient client = HttpClient.newBuilder()
      .version(HttpClient.Version.HTTP_1_1)
      .connectTimeout(Duration.ofSeconds(2))
      .build();

  @Override
  public HttpResponse<InputStream> send(HttpRequest request)
      throws IOException, InterruptedException, URISyntaxException {
    URI u = request.uri();
    URI fixed = new URI(u.getScheme(), u.getUserInfo(), u.getHost(), u.getPort(),
        u.getPath().replaceAll("%2F", "/"), u.getQuery(), u.getFragment());
    HttpRequest.Builder b = HttpRequest.newBuilder(fixed)
        .method(request.method(), request.bodyPublisher().orElse(HttpRequest.BodyPublishers.noBody()))
        .timeout(request.timeout().orElse(REQUEST_TIMEOUT));
    for (Map.Entry<String, List<String>> h : request.headers().map().entrySet()) {
      b.header(h.getKey(), String.join(" ", h.getValue()));
    }
    return client.send(b.build(), HttpResponse.BodyHandlers.ofInputStream());
  }
}
