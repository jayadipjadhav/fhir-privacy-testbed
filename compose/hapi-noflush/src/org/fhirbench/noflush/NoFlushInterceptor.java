package org.fhirbench.noflush;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.interceptor.api.Interceptor;
import ca.uhn.fhir.interceptor.api.Pointcut;
import java.io.FilterWriter;
import java.io.IOException;
import java.io.Writer;

/**
 * Side experiment only (D-HAPI-7), never in the main campaigns: removes HAPI's flush after every JSON value
 * (D-HAPI-6) through HAPI's own extension point, not by patching HAPI.
 *
 * <p>{@code SERVER_OUTGOING_WRITER_CREATED} lets a hook replace the Writer a resource is serialised into. The
 * replacement passes every character straight through to the servlet container's writer and ignores only
 * {@code flush()}, so Tomcat sends the body when its own response buffer is full or when the response ends,
 * instead of one HTTP chunk per JSON value. {@code close()} still closes (and so flushes) the real writer. The bytes
 * of the body are unchanged.
 */
@Interceptor
public class NoFlushInterceptor {

  @Hook(Pointcut.SERVER_OUTGOING_WRITER_CREATED)
  public Writer wrap(Writer writer) {
    return new FilterWriter(writer) {
      @Override
      public void flush() {
        // intentionally empty: the container flushes when its buffer fills or the response completes
      }

      @Override
      public void close() throws IOException {
        out.close();
      }
    };
  }
}
