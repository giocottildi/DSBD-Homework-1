FROM python:3.14-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY services/proto ./services/proto
COPY services/portfolio ./services/portfolio

CMD ["uvicorn", "services.portfolio.app.main:app", "--host", "0.0.0.0", "--port", "8003"]
