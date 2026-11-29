FROM python:3.12-alpine

WORKDIR /app
COPY requirements.txt ./
RUN apk add --no-cache tzdata && pip install --no-cache-dir -r requirements.txt
COPY app/ ./
COPY run.sh /run.sh
CMD ["/run.sh"]
