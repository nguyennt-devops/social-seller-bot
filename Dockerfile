FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --create-home shopbot \
    && mkdir /app/data && chown shopbot:shopbot /app/data
COPY bot.py api.py ./
COPY app ./app
USER shopbot
CMD ["python", "bot.py"]
