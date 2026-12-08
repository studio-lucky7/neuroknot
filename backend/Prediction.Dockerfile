FROM python:3.12-slim
WORKDIR /app
COPY backend/auth-requirements.txt backend/prediction-requirements.txt /app/backend/
COPY ml/requirements.txt /app/ml/
COPY gen/requirements.txt /app/gen/
RUN python -m pip install --no-cache-dir -r backend/prediction-requirements.txt
COPY backend /app/backend
COPY ml /app/ml
COPY gen /app/gen
ENV PYTHONPATH=/app:/app/ml:/app/gen PYTHONUNBUFFERED=1
RUN useradd --create-home neuroknot
USER neuroknot
CMD ["python", "-m", "uvicorn", "backend.prediction_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
