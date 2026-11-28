import os 
from dotenv import load_dotenv

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
DATABASE_URL = os.getenv("DATABASE_URL")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")  # optional: only needed for --provider groq and the judge
API_KEY = os.getenv("API_KEY")            # optional: protects POST /gate when the API is deployed

# Only the database is required everywhere. The model keys are checked when they are used
# (runner.py / judge.py), so the deployed dashboard and API never need your OpenAI key.
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing from .env")

