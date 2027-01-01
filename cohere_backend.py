"""Compatibility entry points for the application and frozen worker."""
from cohere_native import CohereBackend
from cohere_native.worker import worker_main

__all__ = ['CohereBackend', 'worker_main']
