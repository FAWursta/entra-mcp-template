# The OAuth SAML server on Cloud Run. See "On Cloud Run" in docs/sap-setup.md.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY oauth_saml_server.py oauth_saml_server.py.lock ./
# Install exactly the versions in the lock file.
RUN uv export --script oauth_saml_server.py --locked --format requirements.txt -o requirements.txt \
    && uv venv /app/.venv \
    && uv pip install --python /app/.venv -r requirements.txt
USER nobody
# Accept connections from Cloud Run. Cloud Run sets PORT.
ENV HOST=0.0.0.0
CMD ["/app/.venv/bin/python", "oauth_saml_server.py"]
