"""Business logic. Services know nothing about HTTP: they raise the errors in services/errors.py, which app/api/errors.py
turns into responses. They read and write rows through app/repositories, and own the commit/rollback."""
