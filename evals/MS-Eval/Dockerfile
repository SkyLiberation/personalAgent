ARG BASE_IMAGE=lockon0927/toolathlon-task-image:1016beta@sha256:4d04fe4e0a6fdb4946f51bb05120cb44a0eef980231c11252f93b62897afcb9f
FROM ${BASE_IMAGE}

ENV PATH=/workspace/.venv/bin:/root/.local/bin:$PATH
COPY --from=gym /local_servers/arxiv-mcp-server /opt/ms/arxiv-mcp-server
COPY --from=gym /local_servers/arxiv-latex-mcp /opt/ms/arxiv-latex-mcp
COPY --from=gym /local_servers/excel-mcp-server /opt/ms/excel-mcp-server
COPY --from=gym /local_servers/Office-PowerPoint-MCP-Server /opt/ms/Office-PowerPoint-MCP-Server
COPY --from=gym /local_servers/playwright-mcp /opt/ms/playwright-mcp
RUN uv pip install --python /workspace/.venv/bin/python \
    'mcp==1.26.0' 'fastmcp==2.11.0' 'openpyxl==3.1.5' 'python-pptx==1.0.2' \
    /opt/ms/arxiv-mcp-server /opt/ms/arxiv-latex-mcp /opt/ms/excel-mcp-server /opt/ms/Office-PowerPoint-MCP-Server
RUN cd /opt/ms/playwright-mcp && npm ci --no-audit --no-fund && npm run build
WORKDIR /task/workspace
ENTRYPOINT ["/workspace/.venv/bin/python", "-u"]
