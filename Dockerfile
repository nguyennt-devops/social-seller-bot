FROM node:22-alpine AS frontend
WORKDIR /frontend
COPY app/web/package*.json ./
RUN npm ci
COPY app/web ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --create-home shopbot \
    && mkdir /app/data && chown shopbot:shopbot /app/data
COPY bot.py api.py ./
COPY app ./app
COPY --from=frontend /frontend/dist ./app/web/dist
USER shopbot
CMD ["python", "bot.py"]
