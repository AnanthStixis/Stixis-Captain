# Guard model service (prompt-injection classifier). The model is fetched once, at build
# time, at the revision pinned in server.py; the running container needs no internet.
#   docker build -t stixis/captain-guard:qa deploy/guard
FROM python:3.12-slim
RUN useradd --uid 10001 --no-create-home captain
WORKDIR /app
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py ./
RUN python server.py download /model && rm -rf /root/.cache /model/.cache
ENV GUARD_MODEL_DIR=/model HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8090
CMD ["python", "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8090"]
