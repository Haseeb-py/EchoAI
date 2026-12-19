"""Admin knowledge management and scoped read access for existing consumers."""

from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_admin
from app.models.campaign import Campaign, CampaignAgentAssignment
from app.models.knowledge import KnowledgeFile
from app.models.operations import KnowledgeEntry, Lead
from app.models.script import Script
from app.models.user import User
from app.schemas.operations import KnowledgeCreate, KnowledgeMetadata, KnowledgeUpdate
from app.services.knowledge import clear_index, index_entry, mark_knowledge_changed
from app.services.knowledge_documents import parse_document

router = APIRouter(prefix="/knowledge")


def _check_scope(db: Session, campaign_id: str | None, script_id: str | None, *, document: bool = False):
    if (campaign_id is not None and script_id is not None) or (document and not (campaign_id or script_id)):
        raise HTTPException(422, "Choose either a campaign or a script for this document")
    if campaign_id is not None:
        campaign = db.get(Campaign, campaign_id)
        if not campaign:
            raise HTTPException(404, "Campaign not found")
        if campaign.status in {"completed", "archived"}:
            raise HTTPException(409, "Knowledge for a completed or archived campaign is read-only")
    if script_id is not None and not db.get(Script, script_id):
        raise HTTPException(404, "Script not found")


def _entry(db: Session, entry_id: str, *, writing: bool = False) -> KnowledgeEntry:
    if writing:
        # Acquire a write lock before reading the current version, including on SQLite.
        db.execute(update(KnowledgeEntry).where(KnowledgeEntry.id == entry_id)
                   .values(updated_at=KnowledgeEntry.updated_at))
    entry = db.get(KnowledgeEntry, entry_id)
    if not entry:
        raise HTTPException(404, "Knowledge entry not found")
    return entry


def _save(db: Session, entry: KnowledgeEntry, *, reindex: bool = True):
    if reindex:
        index_entry(db, entry)
    mark_knowledge_changed(db)
    db.commit()
    db.refresh(entry)
    return entry


@router.get("")
def list_knowledge(campaign_id: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = db.query(KnowledgeEntry)
    global_notes = KnowledgeEntry.campaign_id.is_(None) & KnowledgeEntry.script_id.is_(None)
    if user.role == "agent":
        assigned = select(Lead.campaign_id).where(Lead.assigned_agent_id == user.id).union(
            select(CampaignAgentAssignment.campaign_id).where(CampaignAgentAssignment.agent_id == user.id)
        )
        query = query.filter(KnowledgeEntry.status == "published")
        if campaign_id and not db.execute(select(Campaign.id).where(Campaign.id == campaign_id, Campaign.id.in_(assigned))).first():
            raise HTTPException(403, "You do not have access to this campaign knowledge")
        if not campaign_id:
            scripts = select(Campaign.script_id).where(Campaign.id.in_(assigned))
            query = query.filter(global_notes | KnowledgeEntry.campaign_id.in_(assigned) | KnowledgeEntry.script_id.in_(scripts))
    if campaign_id:
        scripts = select(Campaign.script_id).where(Campaign.id == campaign_id)
        query = query.filter(global_notes | (KnowledgeEntry.campaign_id == campaign_id) | KnowledgeEntry.script_id.in_(scripts))
    return query.order_by(KnowledgeEntry.updated_at.desc()).all()


@router.post("", status_code=201)
def create_knowledge(payload: KnowledgeCreate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    _check_scope(db, payload.campaign_id, payload.script_id)
    entry = KnowledgeEntry(id=str(uuid4()), **payload.model_dump())
    db.add(entry)
    return _save(db, entry)


@router.put("/{entry_id}")
def update_knowledge(entry_id: str, payload: KnowledgeUpdate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    entry = _entry(db, entry_id, writing=True)
    _check_scope(db, entry.campaign_id, entry.script_id)
    changes = payload.model_dump(exclude_unset=True)
    if any(value is None for field, value in changes.items() if field not in {"campaign_id", "script_id"}):
        raise HTTPException(422, "Knowledge title, category, content, and status cannot be null")
    if entry.filename and "content" in changes:
        raise HTTPException(422, "Replace the document to change its extracted content")
    _check_scope(db, changes.get("campaign_id", entry.campaign_id), changes.get("script_id", entry.script_id),
                 document=bool(entry.filename))
    for field, value in changes.items():
        setattr(entry, field, value)
    return _save(db, entry, reindex=bool({"title", "content", "status"} & changes.keys()))


def _metadata(value: str) -> KnowledgeMetadata:
    if len(value) > 2048:
        raise HTTPException(422, "Document metadata is too long")
    try:
        return KnowledgeMetadata.model_validate_json(value)
    except ValidationError as error:
        raise HTTPException(422, "Invalid document title, category, status, or scope") from error


@router.post("/documents", status_code=201)
def upload_knowledge(metadata: str = Form(...), file: UploadFile = File(...),
                     db: Session = Depends(get_db), _user=Depends(require_admin)):
    payload = _metadata(metadata)
    _check_scope(db, payload.campaign_id, payload.script_id, document=True)
    name, data, content = parse_document(file)
    entry = KnowledgeEntry(id=str(uuid4()), filename=name, content=content, **payload.model_dump())
    db.add(entry)
    db.flush()
    db.add(KnowledgeFile(entry_id=entry.id, data=data))
    return _save(db, entry)


@router.put("/{entry_id}/document")
def replace_knowledge(entry_id: str, metadata: str = Form(...), file: UploadFile = File(...),
                      db: Session = Depends(get_db), _user=Depends(require_admin)):
    payload = _metadata(metadata)
    name, data, content = parse_document(file)
    entry = _entry(db, entry_id, writing=True)
    _check_scope(db, entry.campaign_id, entry.script_id)
    _check_scope(db, payload.campaign_id, payload.script_id, document=True)
    for field, value in payload.model_dump().items():
        setattr(entry, field, value)
    entry.filename, entry.content = name, content
    db.merge(KnowledgeFile(entry_id=entry.id, data=data))
    return _save(db, entry)


@router.get("/{entry_id}/document")
def download_knowledge(entry_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    entry = _entry(db, entry_id)
    document = db.get(KnowledgeFile, entry_id)
    if not document or not entry.filename:
        raise HTTPException(404, "No original file for this entry")
    return Response(document.data, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(entry.filename, safe='')}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
    })


@router.delete("/{entry_id}", status_code=204)
def delete_knowledge(entry_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    entry = _entry(db, entry_id, writing=True)
    _check_scope(db, entry.campaign_id, entry.script_id)
    clear_index(db, entry.id)
    document = db.get(KnowledgeFile, entry.id)
    if document:
        db.delete(document)
        db.flush()
    db.delete(entry)
    mark_knowledge_changed(db)
    db.commit()
    return Response(status_code=204)
