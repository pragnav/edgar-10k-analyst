"""HTTP API: POST /ask returns the answer with its evidence (SQL run, passages cited); GET /health."""
import os
import threading

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import __version__

FIELDS = ("question", "answer", "citations", "invalid_citations", "sql", "searches", "steps", "tokens", "error")


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


def create_app(agent_factory=None):
    """The agent is built on first use, so the app starts (and /health answers) before data or keys exist."""
    app = FastAPI(title="10-K Analyst", version=__version__)
    state, lock = {}, threading.Lock()

    def get_agent():
        with lock:
            if "agent" not in state:
                if agent_factory is None:
                    from .agent import build_agent
                    state["agent"] = build_agent(os.environ.get("TENK_LLM_MODE", "live"))
                else:
                    state["agent"] = agent_factory()
            return state["agent"]

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.post("/ask")
    def ask(req: AskRequest):
        try:
            res = get_agent().ask(req.question)
        except RuntimeError as e:          # missing data or key, replay cache miss, provider daily limit
            raise HTTPException(status_code=503, detail=str(e)) from e
        return {k: res[k] for k in FIELDS}

    return app
