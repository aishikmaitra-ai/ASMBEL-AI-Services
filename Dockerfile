FROM python:3.11-slim AS builder
WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir .

FROM python:3.11-slim AS runner
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# gRPC service port defaults — override at runtime with -e GATEWAY_PORT=... etc.
# These values are read by config/settings.py; the application never uses hardcoded ports.
ENV GATEWAY_PORT=50050 \
    EXTRACT_PORT=50051 \
    SUMMARIZE_PORT=50052 \
    ANALYZE_PORT=50053

# gRPC inter-service addresses — override for multi-host / k8s deployments.
# In single-container mode the localhost defaults derived from the port vars above are correct.
ENV EXTRACT_ADDR="" \
    SUMMARIZE_ADDR="" \
    ANALYZE_ADDR=""

RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser
COPY --from=builder --chown=appuser:appgroup /usr/local/lib/python3.11 /usr/local/lib/python3.11
COPY --chown=appuser:appgroup src/ ./src/
USER appuser

# Document all four gRPC ports. Callers map these with -p <host>:<container>.
# If you change a port via ENV at runtime, re-map it accordingly.
EXPOSE 50050 50051 50052 50053

# Health: confirm the gateway gRPC port is accepting TCP connections.
# Uses GATEWAY_PORT so the check stays correct when the port is overridden.
HEALTHCHECK --interval=15s --timeout=5s --retries=3 \
  CMD python -c "\
import socket, os; \
s = socket.socket(); \
s.settimeout(3); \
s.connect(('localhost', int(os.getenv('GATEWAY_PORT', '50050')))); \
s.close()"

CMD ["python", "-m", "src.main"]
