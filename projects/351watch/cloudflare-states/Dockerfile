# Built with projects/351watch as the build context (wrangler.jsonc: build_context "..").
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends poppler-utils ca-certificates curl git tesseract-ocr tzdata \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir requests==2.32.3 beautifulsoup4==4.12.3 lxml==5.3.0 tzdata
WORKDIR /app/projects/351watch
COPY crawler ./crawler
COPY data/reference ./data/reference
COPY data/towns_oh.json data/towns_mi.json data/towns_va.json data/towns_md.json data/towns_ny.json \
     data/towns_ct.json data/towns_vt.json data/towns_ma_all.json data/towns_ri.json data/neighbors.json ./data/
COPY cloudflare-states/census.csv /app/census.csv
COPY cloudflare-states/run_batch.sh cloudflare-states/run_state.sh cloudflare-states/common.sh cloudflare-states/refresh.sh \
     cloudflare-states/daily.sh cloudflare-states/publish.sh cloudflare-states/publish_live.py /app/
ENV BATCH1_CENSUS_CSV=/app/census.csv PYTHONUNBUFFERED=1
CMD ["sh", "/app/run_batch.sh"]
