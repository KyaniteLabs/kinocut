"""The voice desktop surface: one open conversation client served to a browser on the same host."""

from kinocut.web.voice.desktop_service import VoiceDesktopService, serve_voice

__all__ = ["VoiceDesktopService", "serve_voice"]
