"""The support agent (OpenAI Agents SDK on Gemini, Groq fallback).

Tracing is switched off as soon as this package is imported: there is no OpenAI key, and a
trace would carry customer conversations to a third party.
"""

from agents import set_tracing_disabled

set_tracing_disabled(True)
