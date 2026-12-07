ARG POSTGRES_IMAGE=postgres:16
FROM ${POSTGRES_IMAGE}
COPY docker/init-app-role.sh /docker-entrypoint-initdb.d/01-app-role.sh
