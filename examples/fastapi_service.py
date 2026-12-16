"""A small FastAPI service that emits its production journey.

    pip install "rai-events[fastapi]" uvicorn
    RAI_EVENTS_SYSTEM_ID=SYS-DEMO RAI_EVENTS_BACKEND=file uvicorn examples.fastapi_service:app

What it sends:

- rai.deployment.completed when it starts: which model runs, in which environment, from which release.
- rai.inference.served for a sample of /predict calls (5% here; the SDK's default is 1%, or 5% for a high-risk
  system), and rai.inference.window_summary every minute with counts, latency percentiles and outcomes.
- rai.tool.invoked for each /retention-offer call: a write, so it is governance evidence. Arguments are never sent.

The model is a toy rule (churn when a customer called support at least three times); the events are real.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from rai_events import RaiEvents
from rai_events.blocks import Actor, ModelRef

MODEL = ModelRef("churn-rule", "1.0")
THRESHOLD = 3

rai = RaiEvents.from_env(**({} if os.environ.get("RAI_EVENTS_SOURCE") else {"source": "/churn-api/dev"}))


@asynccontextmanager
async def lifespan(app: FastAPI):
    rai.emit("rai.deployment.completed", {
        "release": os.environ.get("RAI_EVENTS_RELEASE", "churn-api-0.1.0"),
        "environment": rai.defaults["env"], "strategy": "all-at-once", "traffic_percent": 100,
        "deployed": MODEL, "script": "examples/fastapi_service.py",
        "actor": Actor("service", "churn-api")})
    yield
    rai.close()     # sends the last inference window and waits for the queue


app = FastAPI(title="churn demo", lifespan=lifespan)


@app.post("/predict")
@rai.inference(MODEL, sample_rate=float(os.environ.get("CHURN_SAMPLE_RATE", "0.05")), summary_every="1m",
               ai_disclosed=True)
async def predict(features: dict, request_id: str | None = None) -> dict:
    calls = int(features.get("support_calls", 0))
    return {"outcome": "churn" if calls >= THRESHOLD else "stay", "model": f"{MODEL.name}:{MODEL.version}"}


@app.post("/retention-offer")
@rai.tool("retention_offer", writes=True, agent="churn-api", reversible=True)
async def retention_offer(customer_id: str, request_id: str | None = None) -> dict:
    return {"customer_id": customer_id, "offer": "one month free"}
