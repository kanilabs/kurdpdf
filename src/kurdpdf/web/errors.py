"""The error a request handler turns into a JSON reply with an HTTP status."""

from __future__ import annotations

from http import HTTPStatus


class RequestError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
