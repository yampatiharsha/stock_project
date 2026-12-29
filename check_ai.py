"""Quick test of your API key and the AI. Run: python check_ai.py"""
import os

from ai_analyst import MODEL, ask_ai

if not os.environ.get("GEMINI_API_KEY"):
    raise SystemExit("FAILED: GEMINI_API_KEY is not set in this window.")
sample = {"direction": "UP", "analysis": ["This is a connection test with no real prices."]}
try:
    print(ask_ai("TEST", sample, []))
    print(f"\nOK: the AI ({MODEL}) is working.")
except Exception as error:
    raise SystemExit(f"FAILED: {error}")
