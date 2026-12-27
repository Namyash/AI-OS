"""The routes for the conversations: the list, one of them, deleting one, and saying something, which answers with a
stream (text/event-stream): the words of the model as they come."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import StreamingResponse

from backend.api.helper_calls import no_store
from backend.core.errors import DatabaseUnavailable, NotFound
from backend.llm.talk import Answer, Talk
from backend.memory.conversations import Conversation, Conversations, Message, NoSuchConversation

logger = logging.getLogger(__name__)

LONGEST_MESSAGE = 32_000  # letters
# So often the stream says that it is still there, and looks whether the page is.
STILL_THERE_SECONDS = 1.0


class ConversationReply(BaseModel):
    id: str
    title: str
    updated_at: int


class ConversationList(BaseModel):
    conversations: list[ConversationReply]


class MessageReply(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: int
    model_name: str | None
    state: Literal["complete", "stopped", "failed"]


class WholeConversation(ConversationReply):
    messages: list[MessageReply]


class Empty(BaseModel):
    pass


def _says_something(text: str) -> str:
    if not text.strip():
        raise ValueError("it says nothing")
    return text


class NewMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: str | None = Field(max_length=64)
    content: Annotated[str, Field(max_length=LONGEST_MESSAGE), AfterValidator(_says_something)]


@contextmanager
def _database() -> Iterator[None]:
    try:
        yield
    except NoSuchConversation:
        raise NotFound from None
    except sqlite3.Error as error:
        logger.error("the conversations cannot be read or written (%s)", error)
        raise DatabaseUnavailable from error


def conversations_router(conversations: Conversations, talk: Talk) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(no_store)])

    @router.get("/conversations", response_model=ConversationList)
    def everything() -> ConversationList:
        with _database():
            return ConversationList(conversations=[_conversation(one) for one in conversations.all()])

    @router.get("/conversations/{conversation}", response_model=WholeConversation)
    def one(conversation: str) -> WholeConversation:
        with _database():
            found, messages = conversations.one(conversation)
        return WholeConversation(**asdict(found), messages=[_message(message) for message in messages])

    @router.delete("/conversations/{conversation}", response_model=Empty)
    def delete(conversation: str) -> Empty:
        with _database():
            conversations.delete(conversation)
        return Empty()

    @router.post("/messages")
    async def say(request: Request, message: NewMessage) -> StreamingResponse:
        def begin() -> Answer:
            with _database():
                return talk.begin(message.conversation_id, message.content)

        answer = await run_in_threadpool(begin)
        return StreamingResponse(
            _stream(request, answer), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
        )

    @router.post("/messages/stop", response_model=Empty)
    def stop() -> Empty:
        talk.stop()
        return Empty()

    return router


async def _stream(request: Request, answer: Answer) -> AsyncIterator[bytes]:
    """What happens, until the end; or until the page has gone away, and then the answer ends as well."""
    try:
        yield _event(
            "begin",
            {
                "conversation": _conversation(answer.conversation).model_dump(),
                "question": _message(answer.question).model_dump(),
                "answer_id": answer.id,
                "left_out": answer.left_out,
            },
        )
        while not await request.is_disconnected():
            event = await run_in_threadpool(answer.next, STILL_THERE_SECONDS)
            if event is None:
                yield b": still there\n\n"
            elif event.answer is None:
                yield _event(event.name, {"text": event.text})
            else:
                yield _event(event.name, {"answer": _message(event.answer).model_dump(), "problem": event.problem})
                return
    finally:
        answer.stop()


def _event(name: str, data: dict[str, object]) -> bytes:
    return f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


def _conversation(conversation: Conversation) -> ConversationReply:
    return ConversationReply(**asdict(conversation))


def _message(message: Message) -> MessageReply:
    return MessageReply(**asdict(message))
