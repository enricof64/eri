# SPDX-License-Identifier: MPL-2.0
"""Errors in the contract format: {"error": {"code", "message"}}."""
from __future__ import annotations

from fastapi import HTTPException


class ApiError(HTTPException):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(status_code=status, detail={"code": code, "message": message})
        self.code = code
        self.message = message


def body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}
