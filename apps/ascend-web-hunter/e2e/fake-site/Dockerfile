FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir starlette==1.9.0 uvicorn==0.54.0 httpx==0.28.1
COPY app.py .
COPY pages/ ./pages/
COPY files/ ./files/
COPY fixtures/ ./fixtures/
EXPOSE 7031
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "7031"]
