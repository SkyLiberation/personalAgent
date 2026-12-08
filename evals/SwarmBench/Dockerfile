FROM node:24-bookworm-slim AS harness
WORKDIR /opt/dsh
RUN npm install --save-exact --omit=dev --no-audit --no-fund @deepseek-ai/dsh@0.2.3-alpha.4

FROM python:3.11-slim-bookworm
COPY --from=harness /usr/local/bin/node /usr/local/bin/node
COPY --from=harness /opt/dsh /opt/dsh
RUN pip install --no-cache-dir 'pydantic>=2.12,<3'
