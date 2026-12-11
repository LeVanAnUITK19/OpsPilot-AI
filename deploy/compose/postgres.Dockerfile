FROM postgres:18-alpine@sha256:160c9d77c84f677c94b26bd4756374f9e5a482a2d225b727776e4d8ad864bf58

# Keep the stock entrypoint's user switch while replacing its bundled Go binary.
RUN apk add --no-cache 'su-exec=0.3-r0' \
    && rm /usr/local/bin/gosu \
    && ln -s "$(command -v su-exec)" /usr/local/bin/gosu \
    && gosu nobody true
