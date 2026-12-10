FROM python:3.11-slim-bookworm AS workspace
RUN pip install --no-cache-dir PyYAML==6.0.4 numpy==2.4.4 pandas==2.3.3 pypdf==7.1.1

FROM personal-agent-dsh-marathon:local AS sandbox
FROM personal-agent-swarmbench-sdk:0.2.3-alpha.4 AS sdk
COPY --from=sandbox /usr/bin/bwrap /usr/bin/bwrap
