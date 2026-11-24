package org.fhirbench.hapi;

import ca.uhn.fhir.interceptor.api.Hook;
import ca.uhn.fhir.interceptor.api.Interceptor;
import ca.uhn.fhir.interceptor.api.Pointcut;
import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.server.exceptions.BaseServerResponseException;
import ca.uhn.fhir.rest.server.interceptor.auth.AuthorizationConstants;
import ca.uhn.fhir.rest.server.interceptor.auth.AuthorizationInterceptor;
import ca.uhn.fhir.rest.server.interceptor.auth.IAuthRule;
import ca.uhn.fhir.rest.server.interceptor.auth.PolicyEnum;
import ca.uhn.fhir.rest.server.interceptor.auth.RuleBuilder;
import jakarta.servlet.http.HttpServletResponse;
import java.util.List;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.instance.model.api.IIdType;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * V5 (scope.md §5): enforcement inside HAPI with its own AuthorizationInterceptor, used as designed (D-V5-1).
 *
 * <p>{@link #buildRuleList} verifies the token (R1) and returns the generated policy as HAPI rules (D-POL-5); HAPI
 * applies the list to the incoming request and again to every resource it returns, first non-null verdict wins,
 * default DENY (403). The capability statement (metadata) is open, as in the gateway. The rule that allows the
 * incoming request leaves its filter-restricted obligation in the request's user data for
 * {@link FhirbenchConsentInterceptor}.
 *
 * <p>Registered through hapi.fhir.custom-interceptor-classes in V5 only (compose/variants/v5.env); the policy loads
 * from FHIRBENCH_POLICY_DIR / FHIRBENCH_POLICY_DATA_DIR and the token key from TOKEN_ISSUER when HAPI starts.
 *
 * <p>Ordered before the ConsentInterceptor (HAPI's defaults are consent 100, authorization 200) because the consent
 * service needs this request's decision when its operation starts.
 */
@Interceptor(order = FhirbenchAuthorizationInterceptor.ORDER)
public class FhirbenchAuthorizationInterceptor extends AuthorizationInterceptor {

  static final int ORDER = AuthorizationConstants.ORDER_CONSENT_INTERCEPTOR - 50;
  static final String FILTER_KEY = FhirbenchAuthorizationInterceptor.class.getName() + ".filter";

  private static final Logger logger = LoggerFactory.getLogger(FhirbenchAuthorizationInterceptor.class);

  private final FhirbenchPolicy policy;
  private final TokenCheck tokens;
  private final List<IAuthRule> metadataRules = new RuleBuilder().allow("metadata").metadata().build();

  public FhirbenchAuthorizationInterceptor() {
    this(FhirbenchPolicy.shared(), TokenCheck.fromEnv());
    logger.warn("fhirbench V5 policy {} loaded: {} rules in HAPI AuthorizationInterceptor", policy.name(),
        policy.rules().size());
  }

  /** tokens may be null only when every request already carries verified {@link Claims} (build-time check). */
  FhirbenchAuthorizationInterceptor(FhirbenchPolicy policy, TokenCheck tokens) {
    super(PolicyEnum.DENY);
    this.policy = policy;
    this.tokens = tokens;
  }

  @Override
  public List<IAuthRule> buildRuleList(RequestDetails rd) {
    if (rd.getRestOperationType() == RestOperationTypeEnum.METADATA) {
      return metadataRules;
    }
    if (Claims.of(rd) == null) {
      Timing t = Timing.of(rd);
      long t0 = System.nanoTime();
      try {
        rd.getUserData().put(Claims.KEY, tokens.verify(rd.getHeader("Authorization")));
      } finally {
        t.tok = Timing.add(t.tok, System.nanoTime() - t0);
      }
    }
    return policy.rules();
  }

  @Override
  public Verdict applyRulesAndReturnDecision(RestOperationTypeEnum theOperation, RequestDetails theRequestDetails,
      IBaseResource theInputResource, IIdType theInputResourceId, IBaseResource theOutputResource,
      Pointcut thePointcut) {
    Timing t = Timing.of(theRequestDetails);
    long tok0 = Math.max(t.tok, 0);
    long t0 = System.nanoTime();
    Verdict v;
    try {
      v = super.applyRulesAndReturnDecision(theOperation, theRequestDetails, theInputResource, theInputResourceId,
          theOutputResource, thePointcut);
    } finally {
      long elapsed = System.nanoTime() - t0 - (Math.max(t.tok, 0) - tok0);
      if (theOutputResource == null) {
        t.dec = Timing.add(t.dec, elapsed);
      } else {
        t.chk = Timing.add(t.chk, elapsed);
        t.checks++;
      }
    }
    return v;
  }

  /** After every other outgoing-response hook (authorization re-checks, consent filtering). */
  @Hook(value = Pointcut.SERVER_OUTGOING_RESPONSE, order = 1000)
  public void serverTiming(RequestDetails rd, HttpServletResponse response) {
    addTiming(rd, response);
  }

  /** Denials (403) and token failures (401) carry the times measured so far, as in the gateway. */
  @Hook(value = Pointcut.SERVER_HANDLE_EXCEPTION, order = 1000)
  public boolean serverTimingOnError(RequestDetails rd, HttpServletResponse response,
      BaseServerResponseException e) {
    addTiming(rd, response);
    return true;
  }

  private static void addTiming(RequestDetails rd, HttpServletResponse response) {
    Timing t = Timing.peek(rd);
    if (t != null && response != null) {
      String h = t.header();
      if (!h.isEmpty()) {
        response.addHeader(Timing.HEADER, h);
      }
    }
  }
}
