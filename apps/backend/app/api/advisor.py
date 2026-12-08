import uuid
from typing import Any, List, Optional
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, status, Response
from sqlalchemy.orm import Session  # refreshed cache

from app.api import deps
from app.db.database import get_db
from app.models.user import User
from app.models.chat import ChatMessage, ChatMessageFeedback
from app.models.farm import Farm, SoilReport
from app.models.scan import ScanLog
from app.models.expense import Expense
from app.models.calendar import CropCalendar
from app.models.activity import ActivityLog
from app.models.satellite import SatelliteObservation
from app.services.advisor import generate_advisor_response
from app.services.activity_logger import log_activity

router = APIRouter()

# Schema definitions
class MessageIn(BaseModel):
    content: Optional[str] = None
    message: Optional[str] = None
    session_id: Optional[str] = None
    farmer_context: Optional[dict] = None

class FeedbackIn(BaseModel):
    thumbs_up: Optional[bool] = False
    thumbs_down: Optional[bool] = False
    expert_correction: Optional[str] = None

class MessageResponse(BaseModel):
    id: int
    session_id: str
    session_title: str
    sender: str
    content: str
    response: Optional[str] = None
    
    class Config:
        from_attributes = True

class SessionResponse(BaseModel):
    session_id: str
    session_title: str

@router.get("/sessions", response_model=List[SessionResponse])
def get_chat_sessions(
    db: Session = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user)
) -> Any:
    """
    Get all unique chat session IDs and titles for the current user.
    """
    # Fetch distinct session_id and session_title tuples, ordered by creation date
    results = (
        db.query(ChatMessage.session_id, ChatMessage.session_title)
        .filter(ChatMessage.user_id == current_user.id)
        .group_by(ChatMessage.session_id, ChatMessage.session_title)
        .all()
    )
    return [{"session_id": r[0], "session_title": r[1]} for r in results]

@router.get("/sessions/{session_id}", response_model=List[MessageResponse])
def get_session_messages(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user)
) -> Any:
    """
    Get all messages within a specific session.
    """
    messages = (
        db.query(ChatMessage)
        .filter(ChatMessage.user_id == current_user.id, ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.asc())
        .all()
    )
    return [
        MessageResponse(
            id=m.id,
            session_id=m.session_id,
            session_title=m.session_title,
            sender=m.sender,
            content=m.content,
            response=m.content,
        )
        for m in messages
    ]

@router.post("/chat", response_model=MessageResponse)
def post_chat_message(
    *,
    db: Session = Depends(get_db),
    current_user: User = Depends(deps.get_current_user_optional),
    message_in: MessageIn
) -> Any:
    """
    Post a new user message, generate the AI response, save both, and return the AI message.
    """
    user_text = (message_in.content or message_in.message or "").strip()
    if not user_text:
        user_text = "Please provide agronomy advice for my farm crops."

    session_id = message_in.session_id
    is_new_session = False
    
    if not session_id:
        session_id = str(uuid.uuid4())
        is_new_session = True
        
    # Generate a default title from the first message
    session_title = user_text[:40] + "..." if len(user_text) > 40 else user_text
    
    # If not a new session, fetch the existing title
    if not is_new_session:
        existing_msg = (
            db.query(ChatMessage)
            .filter(ChatMessage.user_id == current_user.id, ChatMessage.session_id == session_id)
            .first()
        )
        if existing_msg:
            session_title = existing_msg.session_title
            
    # 1. Save user's message
    user_msg = ChatMessage(
        user_id=current_user.id,
        session_id=session_id,
        session_title=session_title,
        sender="user",
        content=user_text
    )
    db.add(user_msg)
    db.commit()

    # 2. Fetch prior history for context (exclude the just-saved user_msg to avoid duplicate turn)
    history = (
        db.query(ChatMessage)
        .filter(
            ChatMessage.user_id == current_user.id,
            ChatMessage.session_id == session_id,
            ChatMessage.id != user_msg.id,
        )
        .order_by(ChatMessage.created_at.asc())
        .all()
    )
    history_list = [{"sender": msg.sender, "content": msg.content} for msg in history]

    # 3. Gather rich database context for personalization & proactivity
    scans = db.query(ScanLog).filter(ScanLog.user_id == current_user.id).order_by(ScanLog.created_at.desc()).limit(5).all()
    scans_list = [
        {"disease": s.predicted_disease_id, "confidence": s.confidence, "date": s.created_at.strftime("%Y-%m-%d")}
        for s in scans
    ]

    expenses = db.query(Expense).filter(Expense.user_id == current_user.id).order_by(Expense.expense_date.desc()).limit(10).all()
    expenses_list = [
        {"category": e.category, "amount": e.amount, "crop": e.crop, "date": e.expense_date.strftime("%Y-%m-%d")}
        for e in expenses
    ]

    calendars = db.query(CropCalendar).filter(CropCalendar.user_id == current_user.id).order_by(CropCalendar.created_at.desc()).limit(3).all()
    calendars_list = []
    for c in calendars:
        upcoming_events = [
            {"title": ev.title, "type": ev.event_type, "date": str(ev.scheduled_date)}
            for ev in c.events if not ev.is_completed
        ]
        calendars_list.append({
            "name": c.name,
            "crop": c.crop,
            "sow_date": str(c.sow_date),
            "upcoming_events": upcoming_events[:3]
        })

    activities = db.query(ActivityLog).filter(ActivityLog.user_id == current_user.id).order_by(ActivityLog.activity_date.desc()).limit(5).all()
    activities_list = [
        {"type": a.activity_type, "title": a.title, "date": a.activity_date.strftime("%Y-%m-%d")}
        for a in activities
    ]

    # Database resolved farm management & soil health records
    farms = db.query(Farm).filter(Farm.user_id == current_user.id).order_by(Farm.created_at.desc()).all()
    farm_ids = [f.id for f in farms]

    # Query latest Sentinel-1 SAR observations for user's farms
    sar_map = {}
    if farm_ids:
        sar_obs = (
            db.query(SatelliteObservation)
            .filter(SatelliteObservation.farm_id.in_(farm_ids))
            .order_by(SatelliteObservation.observation_date.desc())
            .all()
        )
        for obs in sar_obs:
            if obs.farm_id not in sar_map:
                rvi_val = None
                if obs.vv is not None and obs.vh is not None:
                    try:
                        lin_vv = 10.0 ** (obs.vv / 10.0)
                        lin_vh = 10.0 ** (obs.vh / 10.0)
                        rvi_val = round((4.0 * lin_vh) / (lin_vv + lin_vh), 3) if (lin_vv + lin_vh) > 0 else None
                    except Exception:
                        pass
                sar_map[obs.farm_id] = {
                    "field_id": obs.farm_id,
                    "date": obs.observation_date.strftime("%Y-%m-%d"),
                    "satellite": obs.satellite or "Sentinel-1",
                    "orbit": obs.orbit or "ASCENDING",
                    "polarization": obs.polarization or "VV+VH",
                    "vv": round(obs.vv, 2) if obs.vv is not None else None,
                    "vh": round(obs.vh, 2) if obs.vh is not None else None,
                    "vv_vh_ratio": round(obs.vv_vh_ratio, 2) if obs.vv_vh_ratio is not None else None,
                    "rvi": rvi_val,
                    "condition": obs.model_prediction or "calibrated",
                    "model_prediction": obs.model_prediction or "calibrated"
                }

    farms_list = []
    for f in farms:
        latest_soil = f.soil_reports[0] if f.soil_reports else None
        latest_soil_dict = {
            "ph": latest_soil.ph,
            "nitrogen": latest_soil.nitrogen,
            "phosphorus": latest_soil.phosphorus,
            "potassium": latest_soil.potassium,
            "organic_carbon": latest_soil.organic_carbon,
            "soil_moisture": latest_soil.soil_moisture,
            "electrical_conductivity": latest_soil.electrical_conductivity,
            "temperature": latest_soil.temperature,
            "humidity": latest_soil.humidity,
            "soil_texture": latest_soil.soil_texture,
            "test_date": latest_soil.test_date.strftime("%Y-%m-%d"),
            "source": latest_soil.source
        } if latest_soil else None

        farm_sar = sar_map.get(f.id)
        farms_list.append({
            "id": f.id,
            "name": f.name,
            "size": f.area,
            "area_unit": f.area_unit,
            "state": f.state,
            "district": f.district,
            "village": f.village,
            "gps_coordinates": f.gps_coordinates,
            "crop": f.current_crop,
            "sow_date": str(f.sowing_date) if f.sowing_date else None,
            "irrigation_method": f.irrigation_method,
            "soil_health": latest_soil_dict,
            "sar_telemetry": farm_sar
        })

    # Combine UI context with database resolved logs
    enriched_context = message_in.farmer_context or {}
    # Real-data field alerts (cache only, no network) so the advisor can cite evidence
    field_alerts = []
    try:
        from app.services.realdata.alerts import alerts_from_cache
        for f in farms:
            res = alerts_from_cache(db, f)
            if res and res["alerts"]:
                for a in res["alerts"]:
                    field_alerts.append({**a, "field_name": f.name})
    except Exception:
        pass

    from app.services.satellite import is_demo_user
    enriched_context.update({
        "is_demo_account": is_demo_user(current_user),
        "field_alerts": field_alerts,
        "farms": farms_list,
        "sar_intelligence": list(sar_map.values()),
        "scans": scans_list,
        "expenses": expenses_list,
        "calendars": calendars_list,
        "activities": activities_list
    })

    # Fetch live weather context if not already provided by UI
    if "weather" not in enriched_context:
        try:
            lat, lon = None, None
            state = current_user.state or "Punjab"
            # Try to resolve coordinates from the first farm
            for f in farms:
                if f.gps_coordinates:
                    from app.services.satellite import parse_gps_coordinates
                    flat, flon = parse_gps_coordinates(f.gps_coordinates)
                    if flat is not None and flon is not None:
                        lat, lon = flat, flon
                        state = f.state or state
                        break
            from app.services.weather import get_state_weather
            enriched_context["weather"] = get_state_weather(state, lat, lon)
        except Exception:
            pass


    # 4. Generate advisor answer using context
    ai_response_text = generate_advisor_response(
        user_text,
        history_list,
        farmer_context=enriched_context,
        profile_state=current_user.state,
        profile_name=current_user.full_name
    )

    # 5. Save AI's response
    ai_msg = ChatMessage(
        user_id=current_user.id,
        session_id=session_id,
        session_title=session_title,
        sender="assistant",
        content=ai_response_text
    )
    db.add(ai_msg)
    db.commit()
    db.refresh(ai_msg)

    # Auto-log new conversation starts to the farm activity diary
    if is_new_session:
        try:
            log_activity(
                db,
                user_id=current_user.id,
                activity_type="AI Chat",
                title=f"AI Advisor: {session_title[:60]}",
                description=f"Started a new advisory conversation: \"{user_text[:120]}\"",
                source="auto",
                metadata={"session_id": session_id, "session_title": session_title},
            )
        except Exception:
            pass

    return MessageResponse(
        id=ai_msg.id,
        session_id=ai_msg.session_id,
        session_title=ai_msg.session_title,
        sender=ai_msg.sender,
        content=ai_msg.content,
        response=ai_msg.content
    )

@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_chat_session(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user)
):
    """
    Deletes the entire conversation thread history.
    """
    db.query(ChatMessage).filter(
        ChatMessage.user_id == current_user.id, 
        ChatMessage.session_id == session_id
    ).delete()
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.post("/feedback/{message_id}", status_code=status.HTTP_200_OK)
def post_message_feedback(
    message_id: int,
    feedback: FeedbackIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user)
) -> Any:
    """
    Saves user or expert feedback for a specific chat message.
    """
    # 1. Verify message exists and belongs to current_user (strict cross-user isolation)
    msg = (
        db.query(ChatMessage)
        .filter(ChatMessage.id == message_id, ChatMessage.user_id == current_user.id)
        .first()
    )
    if not msg:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat message not found."
        )
        
    # 2. Check if feedback record already exists
    existing_fb = db.query(ChatMessageFeedback).filter(ChatMessageFeedback.message_id == message_id).first()
    if existing_fb:
        existing_fb.thumbs_up = feedback.thumbs_up
        existing_fb.thumbs_down = feedback.thumbs_down
        if feedback.expert_correction is not None:
            existing_fb.expert_correction = feedback.expert_correction
        db.commit()
        db.refresh(existing_fb)
        return {"status": "Feedback updated", "feedback_id": existing_fb.id}
    else:
        new_fb = ChatMessageFeedback(
            message_id=message_id,
            thumbs_up=feedback.thumbs_up,
            thumbs_down=feedback.thumbs_down,
            expert_correction=feedback.expert_correction
        )
        db.add(new_fb)
        db.commit()
        db.refresh(new_fb)
        return {"status": "Feedback logged", "feedback_id": new_fb.id}

