# syntax=docker/dockerfile:1
# FHIR Info Gateway built from source at a pinned commit (D-GW-1).
# The published image (us-docker.pkg.dev/fhir-proxy-build/stable/fhir-gateway) is linux/amd64 only and
# would run under emulation on Apple Silicon, so we build natively. Build steps mirror the upstream
# Dockerfile at the same commit, minus the network-dependent node/npm install (only needed for the
# spotless formatting check, which we skip) and the test run.
# Our V2 checker (D-GW-8) is compiled into the same jar: its sources are copied into upstream's plugins module
# before the build, so V1-V4 run one identical binary and differ only in configuration.
# Upstream patches (gateway/patches/): 0001 (D-GW-9) sends per-request component times (token verification, access
# decision, upstream call, post-processing) in a Server-Timing response header; 0002 (D-GW-10) adds the OPA Java SDK
# to the plugins module for the V3/V4 checker; 0003 (D-GW-12) logs client errors (4xx) without a stack trace, as HAPI
# does.
# Build context is compose/ (so the build-time policy check can see compose/policies).

ARG MAVEN_IMAGE
ARG RUNTIME_IMAGE

FROM ${MAVEN_IMAGE} AS build
ARG GATEWAY_REPO
ARG GATEWAY_COMMIT
# BuildKit git source: checks out exactly this commit SHA.
ADD ${GATEWAY_REPO}#${GATEWAY_COMMIT} /app
WORKDIR /app
COPY gateway/patches/ /patches/
RUN git apply --verbose /patches/*.patch
COPY gateway/fhirbench/src/ /app/plugins/src/main/java/
RUN --mount=type=cache,target=/root/.m2 \
    mvn --batch-mode -q package -pl exec -am \
      -DskipTests -Dspotless.check.skip=true -Dspotless.apply.skip=true \
      -Dlicense.skip=true -Djacoco.skip=true \
 && ls -l exec/target/fhir-gateway-exec.jar \
 && sha256sum exec/target/fhir-gateway-exec.jar > /fhir-gateway-exec.jar.sha256
# Build-time check (D-POL-5): the Java policy engine must reproduce the Python reference for every exported case
# and every generated policy, or the image is not built.
COPY gateway/fhirbench/policy-cases.json /check/policy-cases.json
COPY policies/ /check/policies/
RUN --mount=type=cache,target=/root/.m2 \
    mvn --batch-mode -q -pl plugins dependency:build-classpath -Dmdep.outputFile=/check/cp.txt \
 && mvn --batch-mode -q -pl plugins dependency:tree -DoutputFile=/dependency-tree.txt \
 && grep -E "open-policy-agent|jackson-(core|databind):" /dependency-tree.txt \
 && java -cp "plugins/target/classes:$(cat /check/cp.txt)" \
      com.google.fhir.gateway.plugin.fhirbench.PolicyCasesCheck /check/policy-cases.json /check/policies

FROM ${RUNTIME_IMAGE}
ARG GATEWAY_COMMIT
# Digest of the build inputs (scripts/host.sh gateway_inputs_sha): setup_host.sh rebuilds when it differs (D-GW-9).
ARG GATEWAY_INPUTS_SHA
LABEL org.opencontainers.image.source="https://github.com/ohs-foundation/fhir-gateway" \
      org.opencontainers.image.revision="${GATEWAY_COMMIT}" \
      org.opencontainers.image.version="0.5.0" \
      fhirbench.inputs_sha256="${GATEWAY_INPUTS_SHA}"
COPY --from=build /app/exec/target/fhir-gateway-exec.jar /opt/gateway/fhir-gateway-exec.jar
COPY --from=build /fhir-gateway-exec.jar.sha256 /dependency-tree.txt /opt/gateway/
RUN useradd --system --uid 10001 gateway
USER 10001
EXPOSE 8080
# Exec form; JVM flags are supplied via JAVA_TOOL_OPTIONS (compose.yaml).
ENTRYPOINT ["java", "-jar", "/opt/gateway/fhir-gateway-exec.jar", "--server.port=8080"]
