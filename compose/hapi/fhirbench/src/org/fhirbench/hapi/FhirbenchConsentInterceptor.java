package org.fhirbench.hapi;

import ca.uhn.fhir.interceptor.api.Interceptor;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.server.interceptor.auth.AuthorizationConstants;
import ca.uhn.fhir.rest.server.interceptor.consent.ConsentInterceptor;
import ca.uhn.fhir.rest.server.interceptor.consent.ConsentOutcome;
import ca.uhn.fhir.rest.server.interceptor.consent.IConsentContextServices;
import ca.uhn.fhir.rest.server.interceptor.consent.IConsentService;
import org.hl7.fhir.instance.model.api.IBaseCoding;
import org.hl7.fhir.instance.model.api.IBaseResource;

/**
 * V5 label filtering (filter-restricted, D-DATA-8) with HAPI's ConsentInterceptor (scope.md §5).
 *
 * <p>When the incoming decision carries the obligation (researcher Observation search at high complexity, set by
 * {@link FhirbenchAuthorizationInterceptor}), the operation PROCEEDs and every resource HAPI is about to return with
 * the restricted label in meta.security is REJECTed, which removes it from the response. Every other request is
 * AUTHORIZED at the start, so the consent service never looks at its resources. Registered in V5 only.
 */
@Interceptor(order = AuthorizationConstants.ORDER_CONSENT_INTERCEPTOR)
public class FhirbenchConsentInterceptor extends ConsentInterceptor {

  public FhirbenchConsentInterceptor() {
    super(new RestrictedLabelFilter(FhirbenchPolicy.shared()));
  }

  static final class RestrictedLabelFilter implements IConsentService {

    private final String system;
    private final String code;

    RestrictedLabelFilter(FhirbenchPolicy policy) {
      this.system = policy.restrictedSystem();
      this.code = policy.restrictedCode();
    }

    @Override
    public ConsentOutcome startOperation(RequestDetails rd, IConsentContextServices services) {
      return Boolean.TRUE.equals(rd.getUserData().get(FhirbenchAuthorizationInterceptor.FILTER_KEY))
          ? ConsentOutcome.PROCEED : ConsentOutcome.AUTHORIZED;
    }

    /** Only willSeeResource is used; false also keeps HAPI's search cache usable for filtered searches. */
    @Override
    public boolean shouldProcessCanSeeResource(RequestDetails rd, IConsentContextServices services) {
      return false;
    }

    @Override
    public ConsentOutcome willSeeResource(RequestDetails rd, IBaseResource resource,
        IConsentContextServices services) {
      long t0 = System.nanoTime();
      try {
        return restricted(resource) ? ConsentOutcome.REJECT : ConsentOutcome.PROCEED;
      } finally {
        Timing t = Timing.of(rd);
        t.post = Timing.add(t.post, System.nanoTime() - t0);
      }
    }

    private boolean restricted(IBaseResource resource) {
      if (resource.getMeta() == null) {
        return false;
      }
      for (IBaseCoding c : resource.getMeta().getSecurity()) {
        if (system.equals(c.getSystem()) && code.equals(c.getCode())) {
          return true;
        }
      }
      return false;
    }
  }
}
