"""Typed request and response bodies for Genie voice routes."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.genie.schemas import CONVERSATION_ID_PATTERN

VoiceLanguage = Literal["en-IN", "te-IN"]


class VoiceTranscribeResponse(BaseModel):
    transcript: str
    language_code: str | None
    language_probability: float | None


class VoiceSpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: str = Field(pattern=CONVERSATION_ID_PATTERN)
    language_code: VoiceLanguage


class VoiceWelcomeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VoiceWelcomeResponse(BaseModel):
    greeting: str
    language_code: Literal["en-IN"]
    speaker: str
    content_type: Literal["audio/wav"]
    audio_base64: str
