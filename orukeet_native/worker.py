"""Isolated native worker; transport uses authenticated, byte-only messages."""
import array
import json
import os
import sys
from multiprocessing.connection import Client


def worker_main(args, recognizer=None):
    """Run worker from an argv list or parsed args; read key from inherited handle.

    ``recognizer`` defaults to the Orukeet NeMo recognizer; sibling backends
    (e.g. Cohere) pass their own class to reuse this transport verbatim.
    """
    if isinstance(args, (list, tuple)):
        args = _parse_args(args)
    if recognizer is None:
        from .nvidia import NvidiaRecognizer as recognizer
    if sys.platform == 'win32':
        import msvcrt
        fd = msvcrt.open_osfhandle(int(args.auth_handle), os.O_RDONLY | os.O_BINARY)
    else:
        fd = int(args.auth_handle)
    with os.fdopen(fd, 'rb') as pipe:
        authkey = pipe.read(32)
    if len(authkey) != 32:
        raise RuntimeError('Invalid worker authentication key')
    connection = Client(args.address, family=args.family, authkey=authkey)
    engine = None
    try:
        while True:
            try:
                request = json.loads(connection.recv_bytes(64 * 1024 * 1024))
            except EOFError:
                break
            try:
                op = request['op']
                if op == 'close':
                    break
                if op == 'load':
                    if engine is not None:
                        engine.close()
                    engine = None
                    engine = recognizer(request['runtime'], request['model'], request['device'])
                    result = {}
                elif op == 'transcribe':
                    if engine is None:
                        raise RuntimeError('No model loaded')
                    samples = array.array('f')
                    with open(request['audio_path'], 'rb') as audio:
                        samples.frombytes(audio.read())
                    result = engine.transcribe(samples)
                else:
                    raise ValueError('Unknown operation')
                response = {'id': request.get('id'), 'result': result}
            except Exception as exc:
                response = {'id': request.get('id'), 'error': str(exc)}
            connection.send_bytes(json.dumps(response).encode('utf-8'))
    finally:
        if engine is not None:
            engine.close()
        connection.close()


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
