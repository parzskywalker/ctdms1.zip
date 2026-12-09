"""Tool registry, levels and trust - the base every OSAI agent builds on.

A tool is a named function with clear inputs (a JSON schema), a description the AI reads, the lowest level that may use
it, and a trust level:
  auto    - the agent runs it and reports afterwards (reading data only)
  approve - the agent prepares the change; a person approves it in the approval queue (phase 3)
  suggest - the agent only explains or drafts; the person decides (e.g. "remember this fact?")
Nothing that writes CTDMS data may be registered as auto - register() refuses it.

Levels sit on top of CTDMS roles and permissions: the agent always works with the asker's own rights and scope (the tool
functions use the same scope checks as the screens), never more.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

STAFF, MANAGER, OWNER = "STAFF", "MANAGER", "OWNER"
LEVELS = [STAFF, MANAGER, OWNER]
TRUST = ("auto", "approve", "suggest")

# CTDMS role -> OSAI level. Any role not listed is Staff. Change here (or give a role ai.admin to make it Owner).
LEVEL_BY_ROLE = {"ADMIN": OWNER, "MANAGEMENT": OWNER, "CFA_MANAGER": MANAGER}


def level_of(user) -> str:
    if user is None:
        return STAFF
    if user.can("ai.admin"):
        return OWNER
    return LEVEL_BY_ROLE.get(getattr(user.role, "code", None), STAFF)


def at_least(user, level: str) -> bool:
    return LEVELS.index(level_of(user)) >= LEVELS.index(level)


@dataclass
class Tool:
    name: str
    description: str
    params: dict                      # JSON schema of the inputs (type: object)
    fn: Callable                      # fn(ctx, **args) -> dict
    min_level: str = STAFF
    trust: str = "auto"
    writes: bool = False              # True = changes CTDMS data (never auto)
    ui: bool = False                  # True = an action on the screen (light up a box), not data


@dataclass
class Context:
    """What a tool may use: the database session and the person asking (their scope applies everywhere)."""
    db: object
    user: object
    today: object = None
    now: object = None          # India time; tests set it, else the clock
    screen: dict = field(default_factory=dict)


REGISTRY: dict[str, Tool] = {}


def register(name: str, description: str, params: dict | None = None, *, min_level: str = STAFF,
             trust: str = "auto", writes: bool = False, ui: bool = False):
    if trust not in TRUST:
        raise ValueError(f"{name}: unknown trust {trust}")
    if writes and trust == "auto":
        raise ValueError(f"{name}: a tool that writes data can never run on auto trust")
    schema = params or {"type": "object", "properties": {}}

    def deco(fn):
        REGISTRY[name] = Tool(name, description, schema, fn, min_level, trust, writes, ui)
        return fn
    return deco


def tools_for(user, names: list[str]) -> list[Tool]:
    """The profile's tools that this person's level allows."""
    return [REGISTRY[n] for n in names if n in REGISTRY and at_least(user, REGISTRY[n].min_level)]
