ARG TOOL_IMAGE
FROM personal-agent-conversation-linux:local AS runtime
FROM ${TOOL_IMAGE}
USER root
COPY --from=runtime /opt/runtime/.venv /opt/runtime/.venv
COPY --from=runtime /usr/bin/bwrap /usr/bin/bwrap
RUN mkdir -p /private/data && chown 65534:65534 /private/data && bwrap --version && /opt/runtime/.venv/bin/python -c "import dishka, pluggy"
ENV PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1
USER 65534:65534
WORKDIR /private/app
