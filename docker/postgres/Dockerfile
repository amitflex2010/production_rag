# gosu ships built with an old Go toolchain that has known vulnerabilities; rebuild it.
FROM golang:1.27.5-trixie AS gosu
RUN CGO_ENABLED=0 go install -trimpath -ldflags="-s -w" github.com/tianon/gosu@1.20

FROM pgvector/pgvector:1.0.0-pg18
# Apply Debian security fixes released after the base image was built.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
COPY --from=gosu /go/bin/gosu /usr/local/bin/gosu
