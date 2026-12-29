"""Data access: the only layer that builds SQL queries.

Functions take the caller's Session and may flush, but never commit or roll back. One business operation often
writes several tables plus an audit row, so the service that owns the operation decides when it is saved.
"""
