# Build from the top folder of the repository: it shares a few files with the app.
FROM python:3.12-slim
WORKDIR /app
COPY club/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shackpanel/__init__.py shackpanel/models.py shackpanel/passwords.py shackpanel/
COPY club club
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
CMD ["python", "-m", "club"]
