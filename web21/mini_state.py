"""Ending mini-app sessions and dropping what widgets stored. No imports from the app, so any module may call it."""


def end_mini(db, *, user_id=None, app_id=None):
    """Drop sessions and unused launches of a student, an app, or one of each."""
    query = {}
    if user_id is not None:
        query["user_id"] = user_id
    if app_id is not None:
        query["app_id"] = app_id
    if not query:
        raise ValueError("Name a student or an app")
    db.mini_sessions.delete_many(query)
    db.mini_launches.delete_many(query)
    db.web_widget_data.delete_many(query)
