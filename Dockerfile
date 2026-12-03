FROM python:3.12-slim

# iputils-ping is needed by the collector (ICMP checks)
RUN apt-get update \
    && apt-get install -y --no-install-recommends iputils-ping \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 nmd \
    && mkdir /data && chown nmd:nmd /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY nmd ./nmd
COPY dashboard ./dashboard

USER nmd
ENV NMD_DB_PATH=/data/nmd.db
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "nmd.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
