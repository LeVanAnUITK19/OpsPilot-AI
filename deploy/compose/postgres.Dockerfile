FROM postgres:18-alpine@sha256:160c9d77c84f677c94b26bd4756374f9e5a482a2d225b727776e4d8ad864bf58

# Keep the stock entrypoint's user switch and remove its bundled Go binary.
RUN apk add --no-cache 'su-exec=0.3-r0' \
    && grep -Fq 'exec gosu postgres' /usr/local/bin/docker-entrypoint.sh \
    && sed -i 's/exec gosu postgres/exec su-exec postgres/' /usr/local/bin/docker-entrypoint.sh \
    && rm /usr/local/bin/gosu \
    && su-exec nobody true
