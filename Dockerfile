FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY civic civic
COPY data data
COPY web web
USER 10001
EXPOSE 8000
CMD ["python","-m","uvicorn","civic.api:app","--host","0.0.0.0","--port","8000"]
