# Use the official Microsoft Playwright image which includes Python and all browser dependencies
FROM mcr.microsoft.com/playwright/python:v1.45.0-noble

# Set the working directory
WORKDIR /app

# Copy the requirements file and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Playwright browsers (Chromium is usually enough)
RUN playwright install chromium

# Copy the rest of the application code
COPY . .

# Set environment variables
ENV PYTHONUNBUFFERED=1

# Command to run the bot
CMD ["python", "telegram_signals.py"]
