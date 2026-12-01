# The image of the household portal (.kiro/specs/household-portal/design.md),
# a copy of dashboard/Dockerfile. Go cross-compiles, so linux/arm64 builds on
# an amd64 runner without emulation. The builder's Go version follows go.mod
# (scripts/ci/portal-check.sh).
FROM --platform=$BUILDPLATFORM golang:1.27.4-trixie@sha256:0265811751813d84b20ece57dc7af6c2f9832595c5e8dc3d138f05aca9f9bf28 AS build
# LDFLAGS strips debug information by default; --build-arg LDFLAGS= keeps it.
ARG TARGETOS TARGETARCH VERSION=dev LDFLAGS="-s -w"
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 GOOS=$TARGETOS GOARCH=$TARGETARCH \
    go build -trimpath -ldflags "${LDFLAGS} -X main.version=${VERSION}" -o /out/portal ./cmd/portal

FROM gcr.io/distroless/static-debian13:nonroot@sha256:8ce6dd87e9823c5b48dcfb2c8604714ccb351ce59607327bcc4957448da279b5
COPY --from=build /out/portal /portal
USER 65532:65532
ENTRYPOINT ["/portal"]
