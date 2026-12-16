"""A LangChain or LangGraph agent's tool calls as ``rai.tool.invoked``.

    from rai_events.integrations.langgraph import RaiCallbackHandler

    handler = RaiCallbackHandler(rai, agent="support-agent", writes={"issue_refund"}, approvals=approvals)
    graph.invoke({"messages": [...]}, config={"callbacks": [handler]})

Each tool call sends ``rai.tool.invoked``: which agent, which tool, read or write, whether a human had to approve
it and who did, and the outcome. The arguments and results are never sent. A write is governance evidence.

``approvals`` is any mapping from a tool call (its run id) or a tool name to the approver, filled in by the human
approval step of the graph (an interrupt), so the event can say who allowed the write. A write that needed approval
and had none is sent with outcome ``blocked``; the graph should not have run it.

The handler follows LangChain's callback protocol (``on_tool_start``, ``on_tool_end``, ``on_tool_error``) by duck
typing, so it needs no LangChain installed; when ``langchain_core`` is there it is also a real
``BaseCallbackHandler``. ``guardrail`` and ``human_review`` send the other agent events from your own nodes.
"""
from __future__ import annotations

import time
from typing import Any, Iterable, Mapping, MutableMapping

from ..blocks import Actor
from ..ids import uuid7
from ..journey import _request

try:   # a real callback handler when LangChain is installed, a plain class otherwise
    from langchain_core.callbacks import BaseCallbackHandler as _Base  # type: ignore[import-not-found]
except Exception:   # noqa: BLE001
    _Base = object  # type: ignore[assignment,misc]

__all__ = ["RaiCallbackHandler"]


class RaiCallbackHandler(_Base):  # type: ignore[misc,valid-type]
    raise_error = False
    run_inline = True

    def __init__(self, rai: Any, *, agent: str, writes: Iterable[str] = (), high_impact: Iterable[str] = (),
                 needs_approval: Iterable[str] | None = None, irreversible: Iterable[str] = (),
                 approvals: Mapping[str, str] | None = None, request_id: str | None = None) -> None:
        self.rai = rai
        self.agent = agent
        self.writes = set(writes)
        self.high_impact = set(high_impact) | self.writes
        self.needs_approval = set(self.writes if needs_approval is None else needs_approval)
        self.irreversible = set(irreversible)
        self.approvals = approvals if approvals is not None else {}
        self.request_id = request_id
        self._open: MutableMapping[str, tuple[str, float, str]] = {}

    # -- LangChain callback protocol
    def on_tool_start(self, serialized: Mapping[str, Any] | None, input_str: str, *, run_id: Any = None,
                      **kwargs: Any) -> None:
        name = (serialized or {}).get("name") or kwargs.get("name") or "tool"
        # the run's own id, else the handler's, else the request being served (@rai.inference or the middleware)
        rid = str((kwargs.get("metadata") or {}).get("request_id") or self.request_id or _request.get() or uuid7())
        self._open[str(run_id)] = (str(name), time.perf_counter(), rid)

    def on_tool_end(self, output: Any, *, run_id: Any = None, **kwargs: Any) -> None:
        self._finish(str(run_id), None)

    def on_tool_error(self, error: BaseException, *, run_id: Any = None, **kwargs: Any) -> None:
        self._finish(str(run_id), error)

    def _finish(self, run_id: str, error: BaseException | None) -> None:
        name, t0, rid = self._open.pop(run_id, ("tool", time.perf_counter(),
                                                     self.request_id or _request.get() or uuid7()))
        mode = "write" if name in self.writes else "read"
        needed = name in self.needs_approval
        approver = self.approvals.get(run_id) or self.approvals.get(name)
        outcome = "error" if error else ("blocked" if needed and not approver else "ok")
        data = {"agent": self.agent, "tool": name, "mode": mode,
                "impact": "high" if name in self.high_impact else "low", "approval_required": needed,
                "approved_by": approver, "outcome": outcome, "reversible": name not in self.irreversible,
                "request_id": rid, "duration_ms": round((time.perf_counter() - t0) * 1000, 3)}
        if error is not None:
            data["error"] = type(error).__name__
        cls = "governance" if mode == "write" or name in self.high_impact else "operational"
        self.rai.emit("rai.tool.invoked", data, evidenceclass=cls)

    # -- other agent events, from your own graph nodes
    def guardrail(self, *, guard: str, rule: str, category: str, action: str, request_id: str) -> str:
        return self.rai.emit("rai.guardrail.triggered", {"guard": guard, "rule": rule, "category": category,
                                                         "action": action, "request_id": request_id})

    def human_review(self, *, request_id: str, reviewer: str, decision: str, seconds_spent: float) -> str:
        """``decision`` is ``confirmed``, ``changed`` or ``rejected``; the reviewer is a person's id."""
        return self.rai.emit("rai.human.reviewed", {"request_id": request_id, "reviewer": Actor("person", reviewer),
                                                    "decision": decision, "seconds_spent": seconds_spent})
