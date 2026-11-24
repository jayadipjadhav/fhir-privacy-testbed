package org.fhirbench.hapi;

import ca.uhn.fhir.interceptor.api.Pointcut;
import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.server.interceptor.auth.AuthorizationFlagsEnum;
import ca.uhn.fhir.rest.server.interceptor.auth.AuthorizationInterceptor.Verdict;
import ca.uhn.fhir.rest.server.interceptor.auth.IAuthRule;
import ca.uhn.fhir.rest.server.interceptor.auth.IRuleApplier;
import ca.uhn.fhir.rest.server.interceptor.auth.PolicyEnum;
import java.util.EnumSet;
import java.util.Set;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.instance.model.api.IIdType;

/**
 * One data-sharing rule of the generated policy as a HAPI {@link IAuthRule} (V5, scope.md §5).
 *
 * <p>A rule applies when the token's organisation, purpose and role equal the rule's; otherwise it returns null and
 * AuthorizationInterceptor moves on to the next rule (padding rules never apply, so every one before the real rule
 * is compared, scope.md §6.4). An applying rule returns ALLOW if all its conditions hold, else DENY. HAPI calls the
 * rule list for the incoming request and again for every resource it returns; conditions are checked against the
 * request in the first case and against the returned resource in the second ({@link Facts}).
 */
final class FhirbenchRule implements IAuthRule {

  private final FhirbenchPolicy policy;
  private final String id;
  private final String org;
  private final String purpose;
  private final String role;
  private final EnumSet<FhirbenchPolicy.Condition> conditions;
  private final boolean filterRestricted;

  FhirbenchRule(FhirbenchPolicy policy, String id, String org, String purpose, String role,
      EnumSet<FhirbenchPolicy.Condition> conditions, boolean filterRestricted) {
    this.policy = policy;
    this.id = id;
    this.org = org;
    this.purpose = purpose;
    this.role = role;
    this.conditions = conditions;
    this.filterRestricted = filterRestricted;
  }

  @Override
  public Verdict applyRule(RestOperationTypeEnum theOperation, RequestDetails theRequestDetails,
      IBaseResource theInputResource, IIdType theInputResourceId, IBaseResource theOutputResource,
      IRuleApplier theRuleApplier, Set<AuthorizationFlagsEnum> theFlags, Pointcut thePointcut) {
    Claims c = Claims.of(theRequestDetails);
    if (c == null || !org.equals(c.org) || !purpose.equals(c.purpose) || !role.equals(c.role)) {
      return null;
    }
    Facts f = theOutputResource == null ? Facts.ofRequest(theRequestDetails)
        : Facts.ofOutput(theRequestDetails, theOutputResource);
    for (FhirbenchPolicy.Condition cond : conditions) {
      if (!policy.holds(cond, c, f)) {
        return new Verdict(PolicyEnum.DENY, this);
      }
    }
    if (theOutputResource == null && filterRestricted && "Observation".equals(f.resource)) {
      // obligation of the incoming decision (high complexity, researchers; Observations only)
      theRequestDetails.getUserData().put(FhirbenchAuthorizationInterceptor.FILTER_KEY, Boolean.TRUE);
    }
    return new Verdict(PolicyEnum.ALLOW, this);
  }

  @Override
  public String getName() {
    return id;
  }
}
