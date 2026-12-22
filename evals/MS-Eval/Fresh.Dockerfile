FROM personal-agent-ms-batch:872ebef
COPY --from=gym /local_servers/woocommerce-mcp /opt/ms/woocommerce-mcp
COPY --from=gym /local_servers/12306-mcp /opt/ms/12306-mcp
COPY --from=gym /local_servers/HowToCook-mcp /opt/ms/HowToCook-mcp
COPY --from=gym /local_servers/youtube-mcp-server /opt/ms/youtube-mcp-server
COPY --from=gym /local_servers/servers/tsconfig.json /opt/ms/servers/tsconfig.json
COPY --from=gym /local_servers/servers/src/memory /opt/ms/servers/src/memory
# The WooCommerce lock omits the PostgreSQL dependencies declared in package.json.
RUN --mount=type=cache,target=/root/.npm \
    printf '%s\n' woocommerce-mcp 12306-mcp HowToCook-mcp youtube-mcp-server servers/src/memory \
    | xargs -P3 -n1 sh -ec 'cd "/opt/ms/$0"; if test "$0" = 12306-mcp; then npm ci --ignore-scripts --prefer-offline --no-audit --no-fund; else npm install --ignore-scripts --prefer-offline --no-audit --no-fund; fi; npm run build'

COPY --from=gym /local_servers/yahoo-finance-mcp /opt/ms/yahoo-finance-mcp
COPY --from=gym /local_servers/mcp-scholarly /opt/ms/mcp-scholarly
COPY --from=gym /local_servers/mcp-youtube-transcript /opt/ms/mcp-youtube-transcript
RUN uv pip install --python /workspace/.venv/bin/python --no-deps --reinstall-package mcp-scholarly \
    /opt/ms/mcp-scholarly /opt/ms/mcp-youtube-transcript \
    && python -c "import mcp_scholarly, mcp_youtube_transcript, pandas, psycopg2"
