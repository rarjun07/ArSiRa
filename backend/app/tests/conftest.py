"""Choose test settings before test modules import the ASGI application."""

import os
from secrets import token_urlsafe

os.environ["APP_ENV"] = "test"
os.environ["DEBUG"] = "false"
os.environ["SECRET_KEY"] = token_urlsafe(48)
