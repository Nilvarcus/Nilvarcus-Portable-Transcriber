"""Isolated Cohere worker; reuses the Orukeet transport with the transcribe.cpp engine."""
import sys

from orukeet_native.worker import worker_main as _orukeet_worker_main


def worker_main(args):
    from .recognizer import CohereRecognizer
    return _orukeet_worker_main(args, recognizer=CohereRecognizer)


def _parse_args(args=None):
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--address', required=True)
    parser.add_argument('--family', required=True)
    parser.add_argument('--auth-handle', required=True)
    return parser.parse_args(args)


def main():
    return worker_main(_parse_args())


if __name__ == '__main__':
    main()
