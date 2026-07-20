"""In-process new-alert signal. The webhook ingest (and the media scrapers)
bump the sequence; the SSE stream in routers/alerts.py watches it and nudges
every connected dashboard to refresh immediately instead of waiting for the
next poll. Single-process only — matches the uvicorn setup in the Dockerfile.
"""
import itertools

_counter = itertools.count(1)
STATE = {"seq": 0}


def bump():
    STATE["seq"] = next(_counter)
