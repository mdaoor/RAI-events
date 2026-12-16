"""Adapters that turn what other tools already record into RAI events.

Each module works without its tool installed: it reads the tool's objects by duck typing (a run's ``info`` and
``data``, an Airflow task context, an OPA decision log entry), so the same code serves a test, a notebook and a
live system. Nothing here imports the tool at module load.

- :mod:`.ci`: ai-handover in CI, every handover version as section, row and gate events.
- :mod:`.mlflow`: experiment, training, evaluation and model registry events from MLflow runs.
- :mod:`.langgraph`: tool calls, guardrails and human review from a LangChain or LangGraph agent's callbacks.
- :mod:`.opa`: OPA decision logs as ``rai.policy.decided``.
- :mod:`.fastapi`: request ids, trace context and error counts for a FastAPI (or any ASGI) service.
- :mod:`.airflow`: pipeline steps, datasets and data quality from Airflow task callbacks.
"""
