# The image of the blog at https://blog.nedsi.io, built and pushed by
# .github/workflows/site-publish.yaml. COPY only, so the linux/arm64 image
# builds on an amd64 runner without emulation. public/ is the Hugo output. The
# nginx config is apps/website/nginx.conf, mounted by the Deployment.
# ghcr.io: the Docker Hub nginxinc/nginx-unprivileged repository is archived.
FROM ghcr.io/nginx/nginx-unprivileged:1.31.11-alpine3.24@sha256:91ef99031c8597c197829080207d8c44cf057ec0f9bbd3b1bfe5824281b4900c
COPY public/ /usr/share/nginx/html/
# The drum charts rendered by drumcharts/, not served yet.
COPY charts-public/ /usr/share/nginx/charts/
USER 101
