# PostgreSQL of the production stack (compose.prod.yaml): the pgvector image with the security updates of its
# Debian packages published after the tag was built (Trivy, SECURITY_MODEL §19). The PostgreSQL packages are held
# at the version pgvector was compiled against; a new PostgreSQL or pgvector version comes with a new base tag.
ARG PGVECTOR_IMAGE=pgvector/pgvector:0.8.7-pg17
FROM ${PGVECTOR_IMAGE}

RUN apt-mark hold $(dpkg-query --show --showformat '${db:Status-Status} ${Package}\n' 'postgresql*' 'libpq*' \
        | awk '$1 == "installed" { print $2 }') \
    && apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && apt-mark unhold $(apt-mark showhold) \
    && rm -rf /var/lib/apt/lists/*
