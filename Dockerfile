FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m app
COPY *.py .
COPY static ./static
USER 10001:10001
EXPOSE 8080
CMD ["gunicorn","--workers","1","--threads","8","--timeout","120","--bind","0.0.0.0:8080","app:app"]
