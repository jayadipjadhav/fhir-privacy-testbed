# syntax=docker/dockerfile:1
# FHIR Info Gateway built from source at a pinned commit (D-GW-1).
# The published image (us-docker.pkg.dev/fhir-proxy-build/stable/fhir-gateway) is linux/amd64 only and
# would run under emulation on Apple Silicon, so we build natively. Build steps mirror the upstream
# Dockerfile at the same commit, minus the network-dependent node/npm install (only needed for the
# spotless formatting check, which we skip) and the test run.

ARG MAVEN_IMAGE
ARG RUNTIME_IMAGE

FROM ${MAVEN_IMAGE} AS build
ARG GATEWAY_REPO
ARG GATEWAY_COMMIT
# BuildKit git source: checks out exactly this commit SHA.
ADD ${GATEWAY_REPO}#${GATEWAY_COMMIT} /app
WORKDIR /app
RUN --mount=type=cache,target=/root/.m2 \
    mvn --batch-mode -q package -pl exec -am \
      -DskipTests -Dspotless.check.skip=true -Dspotless.apply.skip=true \
      -Dlicense.skip=true -Djacoco.skip=true \
 && ls -l exec/target/fhir-gateway-exec.jar \
 && sha256sum exec/target/fhir-gateway-exec.jar > /fhir-gateway-exec.jar.sha256

FROM ${RUNTIME_IMAGE}
ARG GATEWAY_COMMIT
LABEL org.opencontainers.image.source="https://github.com/ohs-foundation/fhir-gateway" \
      org.opencontainers.image.revision="${GATEWAY_COMMIT}" \
      org.opencontainers.image.version="0.5.0"
COPY --from=build /app/exec/target/fhir-gateway-exec.jar /opt/gateway/fhir-gateway-exec.jar
COPY --from=build /fhir-gateway-exec.jar.sha256 /opt/gateway/
RUN useradd --system --uid 10001 gateway
USER 10001
EXPOSE 8080
# Exec form; JVM flags are supplied via JAVA_TOOL_OPTIONS (compose.yaml).
ENTRYPOINT ["java", "-jar", "/opt/gateway/fhir-gateway-exec.jar", "--server.port=8080"]
