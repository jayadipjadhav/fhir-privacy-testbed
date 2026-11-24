# syntax=docker/dockerfile:1
# HAPI FHIR image for every variant (D-V5-2): the pinned upstream image (HAPI_IMAGE) plus the V5 interceptors in
# /app/extra-classes, which the image's PropertiesLauncher already puts on the classpath (loader.path). Nothing in
# HAPI changes; the classes are inert unless hapi.fhir.custom-interceptor-classes names them (V5 only, v5.env).
# The interceptors are compiled and checked against the jars of the pinned war itself, so build and run time see the
# same HAPI, Gson and Jackson versions. Build context is compose/ (the check needs compose/policies).

ARG MAVEN_IMAGE
ARG HAPI_BASE_IMAGE

FROM ${HAPI_BASE_IMAGE} AS hapi

FROM ${MAVEN_IMAGE} AS build
COPY --from=hapi /app/main.war /war/main.war
RUN mkdir -p /war/x && cd /war/x && jar xf ../main.war WEB-INF/lib WEB-INF/lib-provided \
 && ls WEB-INF/lib | grep -E "^(hapi-fhir-server|hapi-fhir-structures-r4|gson|jackson-databind)-[0-9]"
# Token library: auth0 java-jwt 4.5.0, the version the gateway uses (D-V5-1); its only dependency, jackson-databind
# 2.x, is in the war. Checksum recorded from Maven Central (sha1 matched the published .sha1), docs/DECISIONS.md.
ADD --chmod=644 --checksum=sha256:defc50d5066630d46737ba3077e1e13df7201baf5817394c9a4d3d23e2ad3019 \
    https://repo1.maven.org/maven2/com/auth0/java-jwt/4.5.0/java-jwt-4.5.0.jar /ext/java-jwt-4.5.0.jar
COPY hapi/fhirbench/src/ /src/
RUN CP="/war/x/WEB-INF/lib/*:/war/x/WEB-INF/lib-provided/*:/ext/java-jwt-4.5.0.jar" \
 && javac --release 17 -Xlint:all,-processing,-serial,-path -Werror -d /classes -cp "$CP" $(find /src -name '*.java') \
 && jar cf /ext/fhirbench-hapi.jar -C /classes . \
 && sha256sum /ext/*.jar > /ext/fhirbench-hapi.sha256
# Build-time check (D-POL-5): HAPI's AuthorizationInterceptor with the generated rules must reproduce the Python
# reference for every exported case and policy, or the image is not built.
COPY gateway/fhirbench/policy-cases.json /check/policy-cases.json
COPY policies/ /check/policies/
RUN java -cp "/classes:/war/x/WEB-INF/lib/*:/war/x/WEB-INF/lib-provided/*:/ext/java-jwt-4.5.0.jar" \
      org.fhirbench.hapi.V5CasesCheck /check/policy-cases.json /check/policies

FROM ${HAPI_BASE_IMAGE}
# Digest of the build inputs (scripts/host.sh image_inputs_sha hapi): setup_host.sh rebuilds when it differs.
ARG HAPI_INPUTS_SHA
LABEL fhirbench.inputs_sha256="${HAPI_INPUTS_SHA}"
COPY --from=build /ext/ /app/extra-classes/
