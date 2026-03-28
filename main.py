from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import requests
import time
import threading
import asyncio
from typing import Dict, Optional
import json
import os
from datetime import datetime, timedelta
import google.generativeai as genai
from bs4 import BeautifulSoup

app = FastAPI(title="URL Monitor API")

# Configuration from environment variables
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Configure Gemini API
genai.configure(api_key=GEMINI_API_KEY)

class URLRemove(BaseModel):
    url: str

class SLAMonitor(BaseModel):
    url: str
    sla_doc_link: str
    interval: int = 300  # in seconds, default 5 minutes
    
class SLADetails(BaseModel):
    uptime_percentage: Optional[float]
    raw_requirements: str
    breach_benefits: Optional[str] = None

# In-memory storage for SLA monitoring data
sla_monitored_urls: Dict[str, dict] = {}

def send_telegram_message(message: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram not configured")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    data = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message
    }
    try:
        response = requests.post(url, data=data)
        response.raise_for_status()
    except Exception as e:
        print(f"Failed to send Telegram message: {e}")

def fetch_online_content(url: str) -> str:
    """Fetch and extract text from any online SLA URL or document."""
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; SLA-Monitor/1.0)"
        }
        response = requests.get(url, timeout=30, headers=headers)
        response.raise_for_status()

        content_type = response.headers.get('content-type', '').lower()
        content = response.content
        is_pdf = 'pdf' in content_type or url.lower().endswith('.pdf') or content[:4] == b'%PDF'

        if is_pdf:
            try:
                from io import BytesIO
                from pypdf import PdfReader
                reader = PdfReader(BytesIO(content))
                pages = []
                for page in reader.pages:
                    page_text = page.extract_text()
                    if page_text:
                        pages.append(page_text)
                return '\n'.join(pages).strip()
            except Exception as e:
                print(f"PDF parse failed: {e}")
                try:
                    return content.decode('utf-8', errors='ignore')
                except Exception:
                    return ""

        if 'html' in content_type:
            soup = BeautifulSoup(content, 'html.parser')
            for script in soup(['script', 'style']):
                script.decompose()
            text = soup.get_text(separator=' ')
            return ' '.join(part.strip() for part in text.split() if part.strip())

        if 'text' in content_type:
            return response.text

        try:
            return content.decode('utf-8', errors='ignore')
        except Exception:
            return ""
    except Exception as e:
        print(f"Error fetching content: {e}")
        return ""


def extract_uptime_from_text(text: str) -> Optional[float]:
    """Extract an uptime percentage from SLA text using regex fallback."""
    import re
    normalized = re.sub(r'\s+', ' ', text).strip()
    patterns = [
        r'(\d{2,3}(?:\.\d+)?)\s*%\s*(?:uptime|availability|guarantee|service availability|service level agreement|SLA)',
        r'(?:uptime|availability|service availability|monthly uptime)(?:\s+is|\s+of|\s*[:\-])?\s*(\d{2,3}(?:\.\d+)?)\s*%',
        r'SLA(?:\s*[:\-])?\s*(\d{2,3}(?:\.\d+)?)\s*%',
        r'service level(?:\s+agreement)?(?:\s*[:\-])?\s*(\d{2,3}(?:\.\d+)?)\s*%',
        r'monthly uptime(?:\s+percentage)?(?:\s*[:\-])?\s*(\d{2,3}(?:\.\d+)?)\s*%',
    ]

    values = []
    for pattern in patterns:
        for match in re.findall(pattern, normalized, re.IGNORECASE):
            try:
                values.append(float(match))
            except ValueError:
                continue

    if not values:
        for match in re.findall(r'(\d{2,3}(?:\.\d+)?)\s*%', normalized):
            try:
                values.append(float(match))
            except ValueError:
                continue

    values = [value for value in values if 90.0 <= value <= 100.0]
    return max(values) if values else None


def parse_sla_with_gemini(doc_text: str) -> SLADetails:
    """Use Gemini API to parse the SLA uptime percentage from fetched SLA text."""
    try:
        import re
        model = genai.GenerativeModel('gemini-2.5-pro')
        prompt = f"""You are an SLA parser. Analyze the following SLA text and extract only the API uptime percentage requirement and the breach benefits that apply when the SLA fails.

Return only a JSON object with these fields:
- uptime_percentage: the numeric uptime percentage (e.g. 99.9) or null if not found
- breach_benefits: the user benefit, compensation, or service credit available if the SLA is breached, or null if not available
- raw_requirements: the text or clause that supports the extracted uptime percentage

SLA Text:
{doc_text[:4000]}"""
        response = model.generate_content(prompt)
        text = response.text

        json_match = re.search(r'\{.*\}', text, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group())
            uptime_value = data.get('uptime_percentage')
            try:
                uptime_value = float(uptime_value) if uptime_value is not None else None
            except (ValueError, TypeError):
                uptime_value = None
            raw_requirements = data.get('raw_requirements') or text
            breach_benefits = data.get('breach_benefits')
            if isinstance(breach_benefits, str):
                breach_benefits = breach_benefits.strip() or None
            return SLADetails(
                uptime_percentage=uptime_value,
                raw_requirements=raw_requirements,
                breach_benefits=breach_benefits
            )

        # Fallback to regex if Gemini did not return valid JSON
        extracted_uptime = extract_uptime_from_text(doc_text)
        return SLADetails(
            uptime_percentage=extracted_uptime,
            raw_requirements=text,
            breach_benefits=None
        )
    except Exception as e:
        extracted_uptime = extract_uptime_from_text(doc_text)
        print(f"Error parsing SLA with Gemini: {e}")
        return SLADetails(uptime_percentage=extracted_uptime, raw_requirements=str(e), breach_benefits=None)

def check_url(url: str) -> bool:
    try:
        response = requests.get(url, timeout=10)
        return response.status_code == 200
    except Exception as e:
        print(f"Error checking {url}: {e}")
        return False

def check_url_with_metrics(url: str) -> tuple:
    """Check URL and return (success, response_time_ms, status_code)"""
    try:
        start_time = time.time()
        response = requests.get(url, timeout=10)
        response_time_ms = (time.time() - start_time) * 1000
        success = response.status_code == 200
        return success, response_time_ms, response.status_code
    except Exception as e:
        print(f"Error checking {url}: {e}")
        return False, None, None

def check_sla_compliance(url: str, sla_data: dict) -> bool:
    """Check if URL meets SLA requirements"""
    success, response_time_ms, status_code = check_url_with_metrics(url)
    
    # Track metrics
    if 'checks' not in sla_data:
        sla_data['checks'] = []
    
    sla_data['checks'].append({
        'timestamp': time.time(),
        'success': success,
        'response_time_ms': response_time_ms,
        'status_code': status_code
    })
    
    # Keep only last 1000 checks (about 1 day with 5-min intervals)
    if len(sla_data['checks']) > 1000:
        sla_data['checks'] = sla_data['checks'][-1000:]
    
    # Check compliance
    sla_details = sla_data.get('sla_details')
    if not sla_details or not sla_details.uptime_percentage:
        return True
    
    # Check uptime
    successful_checks = sum(1 for c in sla_data['checks'] if c['success'])
    uptime = (successful_checks / len(sla_data['checks'])) * 100 if sla_data['checks'] else 0
    required_uptime = sla_details.uptime_percentage
    if uptime < required_uptime:
        return False
    
    return True


def get_current_uptime(url: str) -> Optional[float]:
    """Return current uptime percentage for a monitored SLA URL."""
    sla_data = sla_monitored_urls.get(url)
    if not sla_data:
        return None
    checks = sla_data.get('checks', [])
    if not checks:
        return None
    successful_checks = sum(1 for c in checks if c.get('success'))
    return (successful_checks / len(checks)) * 100


def monitor_urls():
    while True:
        current_time = time.time()

        # Monitor SLA URLs
        for url, data in list(sla_monitored_urls.items()):
            if current_time - data.get('last_check', 0) >= data['interval']:
                if not check_sla_compliance(url, data):
                    sla_details = data.get('sla_details')
                    message = f"⚠️ SLA ALERT: {url}\nSLA requirements not met!"
                    if sla_details and sla_details.breach_benefits:
                        message += f"\nBreach benefits: {sla_details.breach_benefits}"
                    send_telegram_message(message)
                data['last_check'] = current_time
        
        time.sleep(1)  # Check every second

# Start monitoring thread
threading.Thread(target=monitor_urls, daemon=True).start()

@app.post("/sla-monitor")
def add_sla_monitor(sla: SLAMonitor):
    """Add URL with SLA document for monitoring"""
    if sla.url in sla_monitored_urls:
        raise HTTPException(status_code=400, detail="URL already being monitored for SLA")
    
    try:
        # Fetch and parse SLA document
        doc_text = fetch_online_content(sla.sla_doc_link)
        if not doc_text:
            raise HTTPException(status_code=400, detail="Could not fetch SLA document")
        
        # Parse SLA with Gemini
        sla_details = parse_sla_with_gemini(doc_text)
        
        # Store monitoring data
        sla_monitored_urls[sla.url] = {
            'interval': sla.interval,
            'last_check': 0,
            'sla_doc_link': sla.sla_doc_link,
            'sla_details': sla_details,
            'checks': []
        }
        
        return {
            "message": f"Started SLA monitoring for {sla.url}",
            "sla_requirements": {
                "uptime_percentage": sla_details.uptime_percentage,
                "breach_benefits": sla_details.breach_benefits
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error parsing SLA: {str(e)}")

@app.delete("/sla-monitor")
def remove_sla_monitor(monitor: URLRemove):
    """Remove URL from SLA monitoring"""
    url = monitor.url
    if url not in sla_monitored_urls:
        raise HTTPException(status_code=404, detail="URL not found in SLA monitoring")
    del sla_monitored_urls[url]
    return {"message": f"Stopped SLA monitoring for {url}"}

@app.get("/sla-monitor")
def list_sla_urls():
    """List all URLs being monitored for SLA"""
    result = {}
    for url, data in sla_monitored_urls.items():
        sla_details = data.get('sla_details')
        if sla_details:
            # Calculate current uptime
            successful_checks = sum(1 for c in data.get('checks', []) if c['success'])
            total_checks = len(data.get('checks', []))
            current_uptime = (successful_checks / total_checks * 100) if total_checks > 0 else 0
            
            result[url] = {
                "required_uptime": sla_details.uptime_percentage,
                "current_uptime": round(current_uptime, 2),
                "total_checks": total_checks
            }
    return result

@app.get("/sla-monitor/{url}")
def get_sla_details(url: str):
    """Get detailed SLA monitoring info for a specific URL"""
    # URL decode if necessary
    import urllib.parse
    url = urllib.parse.unquote(url)
    
    if url not in sla_monitored_urls:
        raise HTTPException(status_code=404, detail="URL not found in SLA monitoring")
    
    data = sla_monitored_urls[url]
    sla_details = data.get('sla_details')
    checks = data.get('checks', [])
    
    # Calculate metrics
    successful_checks = sum(1 for c in checks if c['success'])
    total_checks = len(checks)
    current_uptime = (successful_checks / total_checks * 100) if total_checks > 0 else 0
    
    avg_response_time = None
    if checks:
        response_times = [c['response_time_ms'] for c in checks if c['response_time_ms']]
        if response_times:
            avg_response_time = round(sum(response_times) / len(response_times), 2)
    
    return {
        "url": url,
        "sla_requirements": {
            "required_uptime_percentage": sla_details.uptime_percentage
        },
        "current_metrics": {
            "uptime_percentage": round(current_uptime, 2),
            "avg_response_time_ms": avg_response_time,
            "total_checks": total_checks,
            "successful_checks": successful_checks,
            "failed_checks": total_checks - successful_checks
        },
        "sla_compliant": current_uptime >= (sla_details.uptime_percentage or 100)
    }


@app.get("/sla-monitor/{url}/uptime")
def get_sla_uptime(url: str):
    """Get the current computed uptime percentage for a monitored SLA URL."""
    import urllib.parse
    url = urllib.parse.unquote(url)
    uptime = get_current_uptime(url)
    if uptime is None:
        raise HTTPException(status_code=404, detail="URL not found or no uptime data available")
    return {
        "url": url,
        "current_uptime_percentage": round(uptime, 2)
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)