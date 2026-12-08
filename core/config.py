import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

# API Key, Database & Service Auth Tokens
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()
STAFF_AUTH_TOKEN: str = os.getenv("STAFF_AUTH_TOKEN", "").strip()
DEMO_ADMIN_TOKEN: str = os.getenv("DEMO_ADMIN_TOKEN", "").strip()

# Gemini Models
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001").strip()

# App Constants
MAX_IMAGE_BYTES: int = 4 * 1024 * 1024  # 4 MB
ALLOWED_MIME_TYPES: set[str] = {"image/jpeg", "image/png", "image/webp"}
PIN_TTL_HOURS: int = 24
CHALLENGE_TTL_MINUTES: int = 15
