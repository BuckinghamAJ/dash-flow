"""Headless inspection of Dash apps over their own JSON endpoints."""

from dash_interaction_json.load import AppSession, load_app, session

__all__ = ["AppSession", "load_app", "session"]
__version__ = "0.1.0"
