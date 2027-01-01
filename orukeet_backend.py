"""Compatibility entry points for the application and frozen worker."""
from orukeet_native import OrukeetBackend
from orukeet_native.worker import worker_main

__all__ = ['OrukeetBackend', 'worker_main']
