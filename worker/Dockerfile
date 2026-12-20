FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --retries 5 --timeout 120 -r requirements.txt
RUN PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=5 python -m spacy download en_core_web_sm

COPY career_worker ./career_worker

CMD ["celery", "-A", "career_worker.celery_app:app", "worker", "--loglevel=INFO"]
