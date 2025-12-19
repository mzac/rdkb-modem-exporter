FROM python:3.11-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application files
COPY helix_scraper.py .
COPY mqtt_publisher.py .

# Run the MQTT publisher
CMD ["python", "-u", "mqtt_publisher.py"]
