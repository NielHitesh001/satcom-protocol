"""FastAPI application exposing satcom-protocol simulations over REST & WebSocket."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from config import Scenario
from gp_sources import GPFetchError, get_default_sat_group, warm_cache_on_startup
from server.runner import (
    list_scenarios,
    load_raw_scenario,
    manager,
    parse_results_files,
    preview_orbital_elements,
    run_protocol_comparison,
)
from server.serializer import build_terminal_list

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    warm_cache_on_startup()
    yield


app = FastAPI(
    title="satcom-protocol Mission Control API",
    version="0.2.0",
    description="Discrete-event LEO satellite ad-hoc network simulator API (simplified research protocols).",
    lifespan=lifespan,
)

_default_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
_extra_origins = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", "").split(",")
    if origin.strip()
]
_lan_origin_regex = (
    r"^https?://(localhost|127\.0\.0\.1|\[::1\]|"
    r"10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+|"
    r"[a-zA-Z0-9.-]+\.local)(:\d+)?$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys([*_default_origins, *_extra_origins])),
    allow_origin_regex=_lan_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _gp_error_to_http(exc: GPFetchError) -> HTTPException:
    code = exc.status_code if exc.status_code in {401, 403, 404, 429, 500, 502, 503, 504} else 502
    return HTTPException(
        status_code=code,
        detail={
            "endpoint": exc.endpoint,
            "message": exc.message,
            "source": exc.source,
            "backoff_s": exc.backoff_s,
        },
    )


class RunRequest(BaseModel):
    scenario: str = Field(..., min_length=1)
    protocol: Optional[str] = None
    max_sats: Optional[int] = Field(default=None, ge=1, le=1000)
    duration_s: Optional[float] = Field(default=None, gt=0)
    time_step_s: Optional[float] = Field(default=None, gt=0)
    seed: Optional[int] = None
    data_source: str = Field(default="synthetic")
    sat_group: Optional[str] = None
    time_mode: Optional[str] = None


class CompareRequest(BaseModel):
    scenario: str = Field(..., min_length=1)
    max_sats: Optional[int] = Field(default=None, ge=1, le=1000)
    duration_s: Optional[float] = Field(default=None, gt=0)
    time_step_s: Optional[float] = Field(default=None, gt=0)
    seed: Optional[int] = None
    protocols: Optional[List[str]] = None
    data_source: str = Field(default="synthetic")
    sat_group: Optional[str] = None
    time_mode: Optional[str] = None


@app.get("/")
def root() -> dict:
    return {
        "service": "satcom-protocol Mission Control API",
        "status": "ok",
        "health": "/api/health",
        "scenarios": "/api/scenarios",
        "elements": "/api/elements",
        "docs": "/docs",
    }


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/scenarios")
def get_scenarios() -> dict:
    return {
        "scenarios": list_scenarios(),
        "default_sat_group": get_default_sat_group(),
    }


@app.get("/api/scenarios/{name}")
def get_scenario(name: str) -> dict:
    try:
        path, raw = load_raw_scenario(name)
        scenario = Scenario.from_dict(raw)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "filename": path.name,
        "scenario": raw,
        "terminals": build_terminal_list(scenario),
    }


@app.get("/api/elements")
async def get_orbital_elements(
    scenario: str = Query(default="mission_control.yaml", min_length=1),
    source: str = Query(default="synthetic"),
    group: Optional[str] = Query(default=None),
    max_sats: Optional[int] = Query(default=None, ge=1, le=1000),
    time_mode: Optional[str] = Query(default=None),
) -> dict:
    try:
        return await asyncio.to_thread(
            preview_orbital_elements,
            scenario,
            data_source=source,
            sat_group=group,
            max_sats=max_sats,
            time_mode=time_mode,
        )
    except GPFetchError as exc:
        raise _gp_error_to_http(exc) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/run")
def start_run(req: RunRequest) -> dict:
    try:
        # Validate scenario existence and basic overrides early
        _, raw = load_raw_scenario(req.scenario)
        test_dict = dict(raw)
        if req.protocol is not None:
            test_dict["protocol"] = req.protocol
        if req.max_sats is not None:
            test_dict["max_sats"] = req.max_sats
        if req.duration_s is not None:
            test_dict["duration_s"] = req.duration_s
        if req.time_step_s is not None:
            test_dict["time_step_s"] = req.time_step_s
        if req.seed is not None:
            test_dict["seed"] = req.seed
        test_dict["data_source"] = str(req.data_source or "synthetic").strip().lower()
        Scenario.from_dict(test_dict)

        session = manager.start_run(
            req.scenario,
            protocol=req.protocol,
            max_sats=req.max_sats,
            duration_s=req.duration_s,
            time_step_s=req.time_step_s,
            seed=req.seed,
            data_source=req.data_source,
            sat_group=req.sat_group,
            time_mode=req.time_mode,
        )
    except GPFetchError as exc:
        raise _gp_error_to_http(exc) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "run_id": session.run_id,
        "status": session.status,
        "scenario": session.scenario_name,
        "protocol": session.protocol,
        "seed": session.seed,
        "data_source": session.data_source,
        "requested_source": session.requested_source,
        "sat_group": session.sat_group,
        "time_mode": session.time_mode,
        "fallback_used": session.fallback_used,
        "fallback_notice": session.fallback_notice,
        "element_epoch_utc": session.element_epoch_utc,
        "fetched_utc": session.fetched_utc,
        "age_hours": session.age_hours,
        "is_stale": session.is_stale,
    }


@app.get("/api/run/{run_id}/frames")
def get_run_frames(
    run_id: str,
    after: int = Query(default=0, ge=0),
) -> dict:
    session = manager.get_run(run_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")
    frames, next_idx, status, err = session.get_frames_since(after)
    return {
        "run_id": run_id,
        "status": status,
        "error": err,
        "frames": frames,
        "next_index": next_idx,
        "done": status == "completed",
    }


@app.websocket("/ws/run/{run_id}")
async def stream_run(websocket: WebSocket, run_id: str) -> None:
    await websocket.accept()
    session = manager.get_run(run_id)
    if session is None:
        await websocket.send_json({"error": f"Unknown run_id: {run_id}"})
        await websocket.close(code=4404)
        return

    loop = asyncio.get_running_loop()
    backlog, queue, status, err = session.add_subscriber(loop)
    try:
        for frame in backlog:
            await websocket.send_json(frame)

        if status == "completed":
            await websocket.close(code=1000)
            return
        if status == "error":
            await websocket.send_json({"error": err or "Simulation failed"})
            await websocket.close(code=1011)
            return

        sent_count = len(backlog)
        while True:
            kind, payload = await queue.get()
            if kind == "frame":
                if payload["step_index"] >= sent_count:
                    await websocket.send_json(payload)
                    sent_count = payload["step_index"] + 1
            elif kind == "done":
                await websocket.close(code=1000)
                return
            elif kind == "error":
                await websocket.send_json({"error": payload or "Simulation failed"})
                await websocket.close(code=1011)
                return
    except WebSocketDisconnect:
        pass
    finally:
        session.remove_subscriber(queue)


@app.get("/api/run/{run_id}/results")
def get_run_results(run_id: str) -> dict:
    session = manager.get_run(run_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")
    if session.status == "error":
        raise HTTPException(status_code=500, detail=session.error or "Simulation failed")
    if session.status != "completed" or session.csv_path is None or session.manifest_path is None:
        raise HTTPException(status_code=409, detail="Simulation run is still in progress")
    results = parse_results_files(session.csv_path, session.manifest_path)
    return {
        "run_id": run_id,
        **results,
    }


@app.post("/api/compare")
async def compare_protocols(req: CompareRequest) -> dict:
    try:
        return await asyncio.to_thread(
            run_protocol_comparison,
            req.scenario,
            max_sats=req.max_sats,
            duration_s=req.duration_s,
            time_step_s=req.time_step_s,
            seed=req.seed,
            protocols=req.protocols,
            data_source=req.data_source,
            sat_group=req.sat_group,
            time_mode=req.time_mode,
        )
    except GPFetchError as exc:
        raise _gp_error_to_http(exc) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
