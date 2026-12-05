FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY echo ./echo
COPY static ./static
COPY run.py .

EXPOSE 8000
CMD ["uvicorn", "echo.app:app", "--host", "0.0.0.0", "--port", "8000"]
