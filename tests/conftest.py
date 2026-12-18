import os

os.environ.setdefault("SYC_API_KEY", "test-key")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.orders import router


import pytest


@pytest.fixture
def client():
    """The target order service is only an APIRouter; mount it for its sample test."""
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)
