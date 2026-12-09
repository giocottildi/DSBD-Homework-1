FROM python:3.14-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY services/marketdata ./services/marketdata

CMD ["uvicorn", "services.marketdata.app.main:app", "--host", "0.0.0.0", "--port", "8001"]
