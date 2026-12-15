FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=7860 \
    DATABASE_URL=sqlite:////tmp/clearops_agent.db \
    CHECKPOINT_DB_PATH=/tmp/clearops_checkpoints.sqlite

WORKDIR /app

RUN useradd -m -u 1000 clearops
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r /app/requirements.txt

COPY app /app/app
RUN chown -R clearops:clearops /app

USER clearops
EXPOSE 7860

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
