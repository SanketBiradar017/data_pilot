"""Interactive dashboards. Every query is scoped to the signed-in owner; a widget's data source must also belong to that owner."""
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from backend.app.analytics import widget_query as wq
from backend.app.core.exceptions import AppError
from backend.app.core.security import get_current_user, get_db
from backend.app.models import Dashboard, DashboardWidget, User
from backend.app.services import dashboards as svc
from backend.app.services import datasets as ds_svc

router = APIRouter()


def own(db: Session, user: User, dashboard_id: int) -> tuple[Dashboard, list[DashboardWidget]]:
    d = db.get(Dashboard, dashboard_id)
    if not d or d.owner_id != user.id:
        raise AppError("Dashboard not found", 404)
    return d, list(db.scalars(select(DashboardWidget).where(DashboardWidget.dashboard_id == d.id)).all())


class FilterControl(BaseModel):
    column: str = Field(max_length=120)
    label: str = Field("", max_length=80)
    dataset_id: int | None = None


class DashboardIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field("", max_length=500)


class DashboardPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    filters: list[FilterControl] | None = Field(None, max_length=12)


class WidgetIn(BaseModel):
    dataset_id: int
    type: str
    title: str = Field("", max_length=120)
    config: dict = {}
    x: int | None = None
    y: int | None = None
    w: int = 4
    h: int = 3


class LayoutItem(BaseModel):
    id: int
    x: int
    y: int
    w: int
    h: int


class DataIn(BaseModel):
    filters: list[dict] = Field(default_factory=list, max_length=wq.MAX_FILTERS)
    drill: dict[str, list] = Field(default_factory=dict)
    widgets: list[int] | None = None


@router.get("")
def list_dashboards(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(Dashboard).where(Dashboard.owner_id == user.id).order_by(Dashboard.updated_at.desc())).all()
    counts = dict(db.execute(select(DashboardWidget.dashboard_id, func.count()).join(Dashboard).where(Dashboard.owner_id == user.id).group_by(DashboardWidget.dashboard_id)).all())
    return [{"id": d.id, "name": d.name, "description": d.description, "widgets": counts.get(d.id, 0), "updated_at": d.updated_at.isoformat()} for d in rows]


@router.post("", status_code=201)
def create(body: DashboardIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if db.scalar(select(func.count()).select_from(Dashboard).where(Dashboard.owner_id == user.id)) >= svc.MAX_DASHBOARDS:
        raise AppError(f"You can have up to {svc.MAX_DASHBOARDS} dashboards", 409)
    d = Dashboard(owner_id=user.id, name=body.name.strip(), description=body.description.strip())
    db.add(d)
    db.commit()
    return svc.dashboard_out(d, [])


class AutoIn(BaseModel):
    dataset_id: int
    name: str | None = Field(None, max_length=120)


@router.post("/auto", status_code=201)
def auto_dashboard(body: AutoIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Generate a starter dashboard (KPIs, trend, breakdowns, table) from a dataset."""
    from backend.app.services import auto_dashboard as auto

    if db.scalar(select(func.count()).select_from(Dashboard).where(Dashboard.owner_id == user.id)) >= svc.MAX_DASHBOARDS:
        raise AppError(f"You can have up to {svc.MAX_DASHBOARDS} dashboards", 409)
    d, ws = auto.create(db, user, ds_svc.get_dataset(db, user, body.dataset_id), body.name)
    return svc.dashboard_out(d, ws)


@router.get("/{dashboard_id}")
def get_one(dashboard_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return svc.dashboard_out(*own(db, user, dashboard_id))


@router.patch("/{dashboard_id}")
def patch(dashboard_id: int, body: DashboardPatch, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, ws = own(db, user, dashboard_id)
    if body.name is not None:
        d.name = body.name.strip()
    if body.description is not None:
        d.description = body.description.strip()
    if body.filters is not None:
        for f in body.filters:
            if f.dataset_id is not None:
                ds_svc.get_dataset(db, user, f.dataset_id)
        d.filters = [f.model_dump() for f in body.filters]
    db.commit()
    return svc.dashboard_out(d, ws)


@router.delete("/{dashboard_id}", status_code=204)
def delete(dashboard_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, _ = own(db, user, dashboard_id)
    db.delete(d)
    db.commit()


def _validated(db: Session, user: User, body: WidgetIn) -> dict:
    ds = ds_svc.get_dataset(db, user, body.dataset_id)   # 404 unless it is the caller's dataset
    return wq.validate_config(body.type, body.config, svc.frame(ds))


@router.post("/{dashboard_id}/widgets", status_code=201)
def add_widget(dashboard_id: int, body: WidgetIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, ws = own(db, user, dashboard_id)
    if len(ws) >= svc.MAX_WIDGETS:
        raise AppError(f"A dashboard can hold up to {svc.MAX_WIDGETS} widgets", 409)
    cfg = _validated(db, user, body)
    _, _, w, h = svc.clamp_box(0, 0, body.w, body.h)
    x, y = (body.x, body.y) if body.x is not None and body.y is not None else svc.first_free(ws, w, h)
    x, y, w, h = svc.clamp_box(x, y, w, h)
    w_ = DashboardWidget(dashboard_id=d.id, dataset_id=body.dataset_id, type=body.type, title=body.title.strip(), config=cfg, x=x, y=y, w=w, h=h)
    db.add(w_)
    db.commit()
    return svc.widget_out(w_)


def _widget(db: Session, d: Dashboard, wid: int) -> DashboardWidget:
    w = db.get(DashboardWidget, wid)
    if not w or w.dashboard_id != d.id:
        raise AppError("Widget not found", 404)
    return w


@router.put("/{dashboard_id}/widgets/{widget_id}")
def update_widget(dashboard_id: int, widget_id: int, body: WidgetIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, _ = own(db, user, dashboard_id)
    w = _widget(db, d, widget_id)
    w.config, w.dataset_id, w.type, w.title = _validated(db, user, body), body.dataset_id, body.type, body.title.strip()
    db.commit()
    return svc.widget_out(w)


@router.delete("/{dashboard_id}/widgets/{widget_id}", status_code=204)
def delete_widget(dashboard_id: int, widget_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, _ = own(db, user, dashboard_id)
    db.delete(_widget(db, d, widget_id))
    db.commit()


@router.put("/{dashboard_id}/layout")
def save_layout(dashboard_id: int, items: list[LayoutItem], db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, ws = own(db, user, dashboard_id)
    by_id = {w.id: w for w in ws}
    for it in items:
        w = by_id.get(it.id)
        if not w:
            raise AppError("Widget not found", 404)
        w.x, w.y, w.w, w.h = svc.clamp_box(it.x, it.y, it.w, it.h)
    db.commit()
    return svc.dashboard_out(d, ws)


@router.post("/{dashboard_id}/data")
def data(dashboard_id: int, body: DataIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, ws = own(db, user, dashboard_id)
    if body.widgets is not None:
        ws = [w for w in ws if w.id in set(body.widgets)]
    return {"widgets": svc.compute(db, d, ws, body.filters, body.drill)}


@router.get("/{dashboard_id}/filter-options")
def filter_options(dashboard_id: int, dataset_id: int, column: str = Query(max_length=120), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    own(db, user, dashboard_id)
    return wq.distinct_values(svc.frame(ds_svc.get_dataset(db, user, dataset_id)), column)


@router.post("/{dashboard_id}/export.pdf")
def export_pdf(dashboard_id: int, body: DataIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, ws = own(db, user, dashboard_id)
    results = svc.compute(db, d, ws, body.filters, body.drill)
    tmp = Path(tempfile.mkstemp(suffix=".pdf", prefix="dash-")[1])
    svc.render_pdf(tmp, d, ws, results, body.filters)
    safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in d.name).strip() or "dashboard"
    return FileResponse(tmp, media_type="application/pdf", filename=f"{safe}.pdf", background=BackgroundTask(tmp.unlink, missing_ok=True))
