# Test-only derived image: adds the out-of-tree patchbay-powerline collector.
ARG BASE=ghcr.io/dsmorgan/patchbay:latest
FROM ${BASE}
USER root
COPY patchbay_powerline /app/.venv/lib/python3.13/site-packages/patchbay_powerline
RUN mkdir -p /app/.venv/lib/python3.13/site-packages/patchbay_powerline-0.1.0.dist-info \
 && printf 'Metadata-Version: 2.1\nName: patchbay-powerline\nVersion: 0.1.0\n' \
      > /app/.venv/lib/python3.13/site-packages/patchbay_powerline-0.1.0.dist-info/METADATA \
 && printf '[patchbay.collectors]\npowerline = patchbay_powerline:collector\n' \
      > /app/.venv/lib/python3.13/site-packages/patchbay_powerline-0.1.0.dist-info/entry_points.txt
USER 10001:10001
