FROM python:3.15-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements-mcp.txt ./
RUN python -m pip install --no-cache-dir -r requirements-mcp.txt && python -m pip check
COPY ops_agent/ ./ops_agent/
RUN useradd --create-home --uid 10001 opspilot && mkdir data memory && touch audit.jsonl && chown opspilot data memory audit.jsonl
USER opspilot
CMD ["python", "-m", "ops_agent.mcp_server"]
