FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 --create-home icshub && mkdir /data && chown icshub /data
COPY icshub ./icshub
USER icshub
ENV ICS_HUB_HOST=0.0.0.0 ICS_HUB_PORT=8080 ICS_HUB_DB=/data/hub.db
EXPOSE 8080
VOLUME ["/data"]
CMD ["python", "-m", "icshub"]
