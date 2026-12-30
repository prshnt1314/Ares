import os
import uvicorn
from .app import create_app

if __name__ == "__main__":
    uvicorn.run(create_app(os.getenv("ARES_DATABASE_URL") or os.getenv("ARES_DB_PATH", "ares.sqlite")), host=os.getenv("ARES_HOST", "127.0.0.1"), port=int(os.getenv("ARES_PORT", "8000")))
