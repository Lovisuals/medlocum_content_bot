FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt ./
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
 && groupadd --gid 10001 desk && useradd --uid 10001 --gid desk --no-create-home desk
COPY desk/ ./desk/
USER 10001:10001
CMD ["python", "-m", "desk.main"]
