FROM personal-agent-ms-eval:872ebef
COPY --from=gym /local_servers/emails-mcp /opt/ms/emails-mcp
COPY --from=gym /local_servers/mcp-google-sheets /opt/ms/mcp-google-sheets
COPY --from=gym /local_servers/pdf-tools-mcp /opt/ms/pdf-tools-mcp
COPY --from=gym /local_servers/mcp-snowflake-server /opt/ms/mcp-snowflake-server
COPY --from=gym /local_servers/Office-Word-MCP-Server /opt/ms/Office-Word-MCP-Server
RUN uv pip install --python /workspace/.venv/bin/python --no-deps --reinstall-package emails-mcp \
    --reinstall-package mcp-google-sheets --reinstall-package pdf-tools-mcp \
    --reinstall-package mcp-snowflake-server --reinstall-package office-word-mcp-server \
    /opt/ms/emails-mcp /opt/ms/mcp-google-sheets /opt/ms/pdf-tools-mcp \
    /opt/ms/mcp-snowflake-server /opt/ms/Office-Word-MCP-Server sqlparse tomli pypdf pdfplumber
COPY --from=gym /local_servers/filesystem /opt/ms/filesystem
COPY --from=gym /local_servers/mcp-canvas-lms /opt/ms/mcp-canvas-lms
COPY --from=gym /local_servers/Calendar-Autoauth-MCP-Server /opt/ms/Calendar-Autoauth-MCP-Server
COPY --from=gym /local_servers/google-forms-mcp /opt/ms/google-forms-mcp
COPY --from=gym /local_servers/notion-mcp-server /opt/ms/notion-mcp-server
RUN --mount=type=cache,target=/root/.npm \
    printf '%s\n' filesystem mcp-canvas-lms Calendar-Autoauth-MCP-Server google-forms-mcp \
    | xargs -P3 -n1 sh -ec 'cd "/opt/ms/$0"; npm ci --prefer-offline --ignore-scripts --no-audit --no-fund; npm run build'

# The pinned Notion manifest declares pg but its upstream lock omits it.
RUN --mount=type=cache,target=/root/.npm cd /opt/ms/notion-mcp-server && npm install --ignore-scripts --no-audit --no-fund && npm run build
RUN uv pip install --python /workspace/.venv/bin/python pdfplumber pymupdf
# Word imports FastMCP directly. Check the whole server import during the build.
RUN uv pip install --python /workspace/.venv/bin/python 'pydantic==2.12.5' 'fastmcp==2.14.5' 'mcp==1.26.0' \
    && python -c "import fastmcp, word_document_server.main, pdfplumber, fitz"

