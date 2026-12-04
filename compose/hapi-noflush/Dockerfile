# syntax=docker/dockerfile:1
# Side-experiment image (D-HAPI-7): the campaign's HAPI image (HAPI_BENCH_IMAGE, D-V5-2) plus one interceptor that
# removes HAPI's flush after every JSON value. Separate tag, separate sources (outside compose/hapi/), so the
# campaign image and its input digest are unchanged. Used only when HAPI_RUN_IMAGE points at it
# (scripts/noflush_side.sh); the interceptor still does nothing unless HAPI_INTERCEPTORS names it.
#   docker build -f compose/hapi-noflush/Dockerfile --build-arg HAPI_BENCH_IMAGE=... -t <tag> compose/hapi-noflush
ARG MAVEN_IMAGE
ARG HAPI_BENCH_IMAGE

FROM ${HAPI_BENCH_IMAGE} AS hapi

FROM ${MAVEN_IMAGE} AS build
COPY --from=hapi /app/main.war /war/main.war
RUN mkdir -p /war/x && cd /war/x && jar xf ../main.war WEB-INF/lib WEB-INF/lib-provided
COPY src/ /src/
RUN javac --release 17 -Xlint:all,-processing,-path -Werror -d /classes \
      -cp "/war/x/WEB-INF/lib/*:/war/x/WEB-INF/lib-provided/*" $(find /src -name '*.java') \
 && mkdir -p /ext && jar cf /ext/fhirbench-noflush.jar -C /classes .

FROM ${HAPI_BENCH_IMAGE}
COPY --from=build /ext/fhirbench-noflush.jar /app/extra-classes/fhirbench-noflush.jar
