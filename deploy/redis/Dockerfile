# Redis of the production stack (compose.prod.yaml): the official Alpine image with the security updates of its
# Alpine packages published after the tag was built (Trivy, SECURITY_MODEL §19). Redis itself is compiled into
# the image, not an Alpine package: `apk upgrade` leaves it at the tag's version.
ARG REDIS_IMAGE=redis:8.12-alpine
FROM ${REDIS_IMAGE}

RUN apk upgrade --no-cache
