"""Presentation layer (PySide6). Displays state and forwards user intent to services.

Rule: nothing in ``app/ui`` may run OS commands, touch files, or change the
application state directly. It calls application services instead.
"""
