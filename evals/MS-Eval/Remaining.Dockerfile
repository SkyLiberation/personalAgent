FROM personal-agent-ms-fresh:872ebef
COPY --from=gym /local_servers/cli-mcp-server /opt/ms/cli-mcp-server
RUN uv pip install --python /workspace/.venv/bin/python --no-deps /opt/ms/cli-mcp-server pypinyin \
    && command -v cli-mcp-server && python -c "import pypinyin"
COPY --from=gym /local_servers/mcp-npx-fetch /opt/ms/mcp-npx-fetch
RUN --mount=type=cache,target=/root/.npm \
    cd /opt/ms/mcp-npx-fetch && npm ci --ignore-scripts --prefer-offline --no-audit --no-fund && npm run build
# The base image stores its Python interpreter under /root/.local/share/uv.
RUN chmod 711 /root
