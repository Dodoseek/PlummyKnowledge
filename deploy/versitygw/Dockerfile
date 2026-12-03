# The bundled S3 server of the production stack (compose.prod.yaml, profile s3): the versitygw image with the
# security updates of its Alpine packages published after the tag was built (Trivy, SECURITY_MODEL §19).
# versitygw itself is a Go binary of the image, not an Alpine package: `apk upgrade` leaves it at the tag's version.
ARG VERSITYGW_IMAGE=versity/versitygw:v1.11.0
FROM ${VERSITYGW_IMAGE}

RUN apk upgrade --no-cache
