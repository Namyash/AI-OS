"""What every model is asked once, before anybody gives it a real task: can it answer in a fixed form, and does it
understand what a person wants? The tasks are made up, and nothing of them is ever done.

They are few, so that this takes seconds with a small model and about a minute with a larger one. That is enough to
notice a model that is of no use for tasks, and not enough to choose the better of two good ones.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

# What is stored about a model belongs to these tasks, this wording and this engine. Whoever changes one of them adds 1:
# then every model is tried again the next time it is loaded.
EDITION = 1


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateFolder(Step):
    action: Literal["create_folder"]
    name: str = Field(max_length=60)


class DeleteFile(Step):
    action: Literal["delete_file"]
    name: str = Field(max_length=60)


class SetTimer(Step):
    action: Literal["set_timer"]
    minutes: int = Field(ge=0, le=24 * 60)


class Steps(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[Annotated[CreateFolder | DeleteFile | SetTimer, Field(discriminator="action")]] = Field(max_length=4)


FORM: dict[str, Any] = Steps.model_json_schema()
# Measured with a small real model: with the steps written as they have to be written it understood more than with the
# same in sentences (docs/architecture/LOCAL_AI_DESIGN.md, "What a model is able to do").
INSTRUCTIONS = """Write down as JSON what is to be done for the person: {"steps": [...]}. Possible steps:
{"action": "create_folder", "name": "..."}
{"action": "delete_file", "name": "..."}
{"action": "set_timer", "minutes": ...}
When nothing of this is wanted: {"steps": []}"""
LONGEST_ANSWER = 150  # tokens. The longest right one has about 40


@dataclass(frozen=True, slots=True)
class Task:
    text: str
    steps: list[dict[str, object]]  # that a person would understand from it


TASKS = (
    Task("Make a folder called Letters.", [{"action": "create_folder", "name": "Letters"}]),
    Task("Wake me in 25 minutes.", [{"action": "set_timer", "minutes": 25}]),
    Task(
        "I do not need the file old-notes.txt any more. Throw it away.",
        [{"action": "delete_file", "name": "old-notes.txt"}],
    ),
    Task(
        "First make a folder called Photos, then set a timer for ten minutes.",
        [{"action": "create_folder", "name": "Photos"}, {"action": "set_timer", "minutes": 10}],
    ),
    Task("How high is the highest mountain on earth?", []),
)


@dataclass(frozen=True, slots=True)
class Tried:
    """How a model has done so far."""

    asked: int = 0
    kept: int = 0  # so many answers had the form
    right: int = 0  # and so many of them said what was wanted

    @property
    def is_complete(self) -> bool:
        return self.asked == len(TASKS)

    def with_answer(self, task: Task, answer: str) -> Tried:
        try:
            understood = Steps.model_validate_json(answer).model_dump()["steps"]
        except ValidationError:
            return replace(self, asked=self.asked + 1)
        return Tried(self.asked + 1, self.kept + 1, self.right + (understood == task.steps))

    def given_up(self) -> Tried:
        """Whatever has not been asked counts as not understood."""
        return replace(self, asked=len(TASKS))
