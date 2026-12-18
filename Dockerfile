FROM python:3.14-slim

# The release workflow passes the git tag.
ARG VERSION=dev
ENV SILENCE_SERVER_VERSION=$VERSION \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Unprivileged user; logs/ is where LogToFile and SaveToDB write.
RUN useradd --system --uid 1000 --no-create-home app && mkdir -p logs && chown app logs
USER app

EXPOSE 38955
CMD ["python", "silence-server.py"]
