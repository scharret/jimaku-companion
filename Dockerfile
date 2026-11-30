FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir requests==2.32.* \
 && useradd -u 1000 -m app
WORKDIR /app
COPY companion/ /app/companion/
USER app
EXPOSE 8099
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-m", "companion.healthcheck"]
ENTRYPOINT ["python", "-m", "companion"]
