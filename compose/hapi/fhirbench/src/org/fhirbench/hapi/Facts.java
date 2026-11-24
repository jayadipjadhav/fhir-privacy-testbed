package org.fhirbench.hapi;

import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import org.hl7.fhir.instance.model.api.IBaseResource;
import org.hl7.fhir.r4.model.Observation;
import org.hl7.fhir.r4.model.Patient;

/**
 * What a rule's conditions are checked against (policy_ref.Request): resource type, interaction and patient.
 *
 * <p>For the incoming request these come from the request, as in the gateway (the id of a Patient read, or the
 * patient parameter of a search), and are computed once per request. For each resource HAPI returns they come from
 * that resource: its type and the patient it belongs to (a Patient's own id, an Observation's subject), so the
 * per-resource re-check that AuthorizationInterceptor performs tests the data actually leaving the server.
 */
final class Facts {

  static final String KEY = Facts.class.getName();

  final String resource;
  final String interaction;
  final String patient;

  Facts(String resource, String interaction, String patient) {
    this.resource = resource;
    this.interaction = interaction;
    this.patient = patient;
  }

  static String interaction(RestOperationTypeEnum op) {
    return op == RestOperationTypeEnum.READ ? "read" : op == RestOperationTypeEnum.SEARCH_TYPE ? "search" : "other";
  }

  /** The request's facts, computed on first use and kept in the request's user data. */
  static Facts ofRequest(RequestDetails rd) {
    Facts f = (Facts) rd.getUserData().get(KEY);
    if (f == null) {
      String resource = rd.getResourceName();
      String interaction = interaction(rd.getRestOperationType());
      f = new Facts(resource, interaction, requestPatient(rd, resource, interaction));
      rd.getUserData().put(KEY, f);
    }
    return f;
  }

  /** The facts of one resource the server is about to return. */
  static Facts ofOutput(RequestDetails rd, IBaseResource res) {
    String type = res.fhirType();
    String patient = null;
    if (res instanceof Patient) {
      patient = res.getIdElement().getIdPart();
    } else if (res instanceof Observation) {
      Observation o = (Observation) res;
      if (o.hasSubject() && "Patient".equals(o.getSubject().getReferenceElement().getResourceType())) {
        patient = o.getSubject().getReferenceElement().getIdPart();
      }
    }
    return new Facts(type, interaction(rd.getRestOperationType()), patient);
  }

  private static String requestPatient(RequestDetails rd, String resource, String interaction) {
    if ("read".equals(interaction)) {
      return "Patient".equals(resource) && rd.getId() != null ? rd.getId().getIdPart() : null;
    }
    if ("search".equals(interaction)) {
      String[] v = rd.getParameters() == null ? null : rd.getParameters().get("patient");
      if (v == null || v.length == 0 || v[0] == null || v[0].isEmpty()) {
        return null;
      }
      return v[0].startsWith("Patient/") ? v[0].substring("Patient/".length()) : v[0];
    }
    return null;
  }
}
