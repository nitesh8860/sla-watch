# URL Monitor API

A Python FastAPI application that monitors URLs at regular intervals and sends Telegram notifications on failure.

## Setup

1. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

2. Configure environment variables:
   - Create a Telegram bot via @BotFather and get the token.
   - Get your chat ID:
     - Option 1: Start a chat with @userinfobot on Telegram and send `/start`. It will reply with your chat ID.
     - Option 2: Send a message to your bot, then visit `https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates` to see the chat ID in the response.
   - Get a Gemini API key from [Google AI Studio](https://makersuite.google.com/app/apikey).
   - Export the keys before running the app:

     ```bash
     export TELEGRAM_BOT_TOKEN="your-telegram-bot-token"
     export TELEGRAM_CHAT_ID="your-chat-id"
     export GEMINI_API_KEY="your-gemini-api-key"
     ```

   - Optionally keep local secrets in a `.env` file and load them before starting the app. Do not commit `.env` to GitHub.

3. Run the application:
   ```bash
   python main.py
   ```

The API will be available at http://localhost:8000

## SLA Monitoring Endpoints

### POST /sla-monitor

Add a URL to monitor with SLA verification.

**Request Body:**

```json
{
  "url": "https://github.com",
  "sla_doc_link": "https://assets.ctfassets.net/8aevphvgewt8/7rEf04yu01oTt1cGyeXz03/f58072058dfb2f1fb25cb80b0b285890/GitHub.Online.Services.SLA_20210630_locked",
  "interval": 300
}
```

**Response:**

```json
{
  "message": "Started SLA monitoring for https://github.com",
  "sla_requirements": {
    "uptime_percentage": 99.9,
    "max_response_time_ms": 1000,
    "max_downtime_per_month_mins": 43
  }
}
```

**Example curl:**

```bash
curl -X POST http://localhost:8000/sla-monitor \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://github.com",
    "sla_doc_link": "https://assets.ctfassets.net/8aevphvgewt8/7rEf04yu01oTt1cGyeXz03/f58072058dfb2f1fb25cb80b0b285890/GitHub.Online.Services.SLA_20210630_locked",
    "interval": 300
  }'
```

### GET /sla-monitor

List all URLs being monitored for SLA compliance.

**Response:**

```json
{
  "https://github.com": {
    "required_uptime": 99.9,
    "current_uptime": 99.95,
    "max_response_time_ms": 1000,
    "total_checks": 45
  }
}
```

**Example curl:**

```bash
curl http://localhost:8000/sla-monitor
```

### GET /sla-monitor/{url}

Get detailed SLA monitoring information for a specific URL.

**Example curl:**

```bash
curl "http://localhost:8000/sla-monitor/https%3A%2F%2Fgithub.com"
```

**Response:**

```json
{
  "url": "https://github.com",
  "sla_requirements": {
    "required_uptime_percentage": 99.9,
    "max_response_time_ms": 1000,
    "max_downtime_per_month_mins": 43
  },
  "current_metrics": {
    "uptime_percentage": 99.95,
    "avg_response_time_ms": 245.5,
    "total_checks": 45,
    "successful_checks": 44,
    "failed_checks": 1
  },
  "sla_compliant": true
}
```

### DELETE /sla-monitor

Stop monitoring a URL for SLA compliance.

**Request Body:**

```json
{
  "url": "https://github.com"
}
```

**Response:**

```json
{
  "message": "Stopped SLA monitoring for https://github.com"
}
```

**Example curl:**

```bash
curl -X DELETE http://localhost:8000/sla-monitor \
  -H "Content-Type: application/json" \
  -d '{"url": "https://github.com"}'
```

## How it works

- URLs are checked periodically based on their configured interval
- If a URL returns a non-200 status code or fails to respond, a Telegram message is sent
- Monitoring runs in a background thread
- Data is stored in memory (not persistent across restarts)

## SLA Monitoring Features

- **Automatic SLA Parsing**: Upload a PDF SLA document link, and the system uses Gemini API to extract requirements
- **Compliance Tracking**: Continuously monitors uptime percentage and response times
- **Smart Alerts**: Sends Telegram alerts when SLA requirements are not met
- **Metrics Collection**: Tracks detailed metrics including uptime, response times, and check history
- **Real-time Status**: Query current SLA compliance status at any time
