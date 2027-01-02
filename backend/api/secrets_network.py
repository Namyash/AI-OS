"""HTTP routes for M5.2 secrets vault (names only!) and M5.3 per-account network controls."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import no_store
from backend.core.errors import DatabaseUnavailable, NotFound, Refused
from backend.core.logging import register_secret, unregister_secret
from backend.security.network_policy import NetworkPolicy, NetworkPolicyError
from backend.security.secrets_vault import SecretsVault, VaultError


class SecretMetaReply(BaseModel):
    name: str
    updated_at: int


class SecretListReply(BaseModel):
    secrets: list[SecretMetaReply]


class SetSecretRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=8192)


class NetworkRuleReply(BaseModel):
    id: str
    account: str
    host: str
    duration: str
    created_at: int
    used: bool


class NetworkRuleListReply(BaseModel):
    rules: list[NetworkRuleReply]


class AllowNetworkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: str = Field(min_length=1, max_length=64)
    host: str = Field(min_length=1, max_length=255)
    duration: Literal["once", "session", "always"] = "once"


class SecurityControlRefused(Refused):
    code = "security_refused"
    message = "That security change was refused"


def secrets_and_network_router(database: Path, vault_key_path: Path) -> APIRouter:
    router = APIRouter(dependencies=[Depends(no_store)])
    vault = SecretsVault(database, vault_key_path)
    network = NetworkPolicy(database)

    # ------------------------------------------------------------------ secrets (M5.2)
    @router.get("/v1/secrets", response_model=SecretListReply)
    def list_secrets() -> SecretListReply:
        try:
            return SecretListReply(
                secrets=[SecretMetaReply(name=s.name, updated_at=s.updated_at) for s in vault.list_names()]
            )
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/secrets", response_model=SecretMetaReply)
    def set_secret(request: SetSecretRequest) -> SecretMetaReply:
        register_secret(request.value)
        try:
            meta = vault.set_secret(request.name, request.value)
            return SecretMetaReply(name=meta.name, updated_at=meta.updated_at)
        except VaultError as exc:
            raise SecurityControlRefused(exc.reason, exc.detail) from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc
        finally:
            unregister_secret(request.value)

    @router.delete("/v1/secrets/{name}")
    def delete_secret(name: str) -> dict[str, bool]:
        try:
            if not vault.delete_secret(name):
                raise NotFound
            return {"deleted": True}
        except VaultError as exc:
            raise SecurityControlRefused(exc.reason, exc.detail) from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    # ------------------------------------------------------------------ network (M5.3)
    @router.get("/v1/network/rules", response_model=NetworkRuleListReply)
    def list_network_rules() -> NetworkRuleListReply:
        try:
            return NetworkRuleListReply(
                rules=[
                    NetworkRuleReply(
                        id=r.id,
                        account=r.account,
                        host=r.host,
                        duration=r.duration,
                        created_at=r.created_at,
                        used=r.used,
                    )
                    for r in network.list_rules()
                ]
            )
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/network/rules", response_model=NetworkRuleReply)
    def allow_network(request: AllowNetworkRequest) -> NetworkRuleReply:
        try:
            rule = network.allow(account=request.account, host=request.host, duration=request.duration)
            return NetworkRuleReply(
                id=rule.id,
                account=rule.account,
                host=rule.host,
                duration=rule.duration,
                created_at=rule.created_at,
                used=rule.used,
            )
        except NetworkPolicyError as exc:
            raise SecurityControlRefused(exc.reason, exc.detail) from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.delete("/v1/network/rules/{rule_id}")
    def revoke_network(rule_id: str) -> dict[str, bool]:
        try:
            if not network.revoke(rule_id):
                raise NotFound
            return {"revoked": True}
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    return router
