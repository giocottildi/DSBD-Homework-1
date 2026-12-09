FROM python:3.14-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY services/client ./services/client

CMD ["uvicorn", "services.client.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
