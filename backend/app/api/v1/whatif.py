"""What-if scenario simulation: actual baseline, projected scenarios, AI-style insights, saved simulations."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.analytics import whatif
from backend.app.core.exceptions import AppError, NotFound
from backend.app.core.security import get_current_user, get_db
from backend.app.models import User, WhatIfScenario
from backend.app.schemas.api import WhatIfSaveIn, WhatIfSimulateIn
from backend.app.services import datasets as ds_svc

router = APIRouter()
MAX_SAVED = 50


def _frame(db: Session, user: User, dataset_id: int):
    ds = ds_svc.get_dataset(db, user, dataset_id)
    if ds.kind != "table":
        raise AppError("What-if simulation needs a tabular dataset")
    return ds, ds_svc.load_df(ds)


def _iso(d) -> str:
    return d.isoformat() if d else ""


def _out(r: WhatIfScenario) -> dict:
    return {"id": r.id, "dataset_id": r.dataset_id, "name": r.name, "config": r.config, "created_at": _iso(r.created_at), "updated_at": _iso(r.updated_at)}


def _own(db: Session, user: User, sid: int) -> WhatIfScenario:
    r = db.get(WhatIfScenario, sid)
    if not r or r.owner_id != user.id:   # same response for "missing" and "someone else's": no existence leak
        raise NotFound("Saved simulation not found")
    return r


def _config(body: WhatIfSaveIn) -> dict:
    scn = [{"name": s.name, "kind": s.kind, "assumptions": whatif.clean_assumptions(s.assumptions)} for s in body.scenarios]
    names = [s["name"].strip().lower() for s in scn]
    if len(set(names)) != len(names):
        raise AppError("Scenario names must be unique")
    return {"revenue": body.revenue, "cost": body.cost, "quantity": body.quantity, "date": body.date, "window": body.window, "scenarios": scn}


@router.get("/baseline/{dataset_id}")
def baseline(dataset_id: int, revenue: str | None = None, cost: str | None = None, quantity: str | None = None, date: str | None = None, window: str = "all",
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _, df = _frame(db, user, dataset_id)
    return whatif.baseline(df, revenue, cost, quantity, date, window)


@router.post("/simulate")
def simulate(body: WhatIfSimulateIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ds, df = _frame(db, user, body.dataset_id)
    res = whatif.simulate(df, [s.model_dump() for s in body.scenarios], body.revenue, body.cost, body.quantity, body.date, body.window, body.number_mode)
    res["narrative"], res["ai_enhanced"] = whatif.narrate(res, body.number_mode) if body.narrative else (None, False)
    ds_svc.audit(db, user, "whatif.simulate", f"dataset={ds.id} n={len(body.scenarios)}")
    return res


@router.get("/saved")
def saved(dataset_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(WhatIfScenario).where(WhatIfScenario.owner_id == user.id).order_by(WhatIfScenario.updated_at.desc())
    if dataset_id is not None:
        q = q.where(WhatIfScenario.dataset_id == dataset_id)
    return [_out(r) for r in db.scalars(q)]


@router.post("/saved", status_code=201)
def save(body: WhatIfSaveIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ds_svc.get_dataset(db, user, body.dataset_id)   # must be the caller's dataset
    if db.scalar(select(func.count()).select_from(WhatIfScenario).where(WhatIfScenario.owner_id == user.id)) >= MAX_SAVED:
        raise AppError(f"You can keep up to {MAX_SAVED} saved simulations. Delete one first.")
    r = WhatIfScenario(owner_id=user.id, dataset_id=body.dataset_id, name=body.name.strip(), config=_config(body))
    db.add(r)
    db.commit()
    return _out(r)


@router.put("/saved/{sid}")
def update(sid: int, body: WhatIfSaveIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = _own(db, user, sid)
    ds_svc.get_dataset(db, user, body.dataset_id)
    r.dataset_id, r.name, r.config = body.dataset_id, body.name.strip(), _config(body)
    db.commit()
    return _out(r)


@router.delete("/saved/{sid}", status_code=204)
def delete(sid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    db.delete(_own(db, user, sid))
    db.commit()
