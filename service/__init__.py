"""Netcore automation API: accepts jobs over HTTP and runs them, one at a time, with the script engine.

    api     validates a request and stores it as a job        (container "api": no Netcore credentials)
    worker  runs the stored jobs through an ExecutionAdapter   (container "worker": no open port)

They share only the data folder: a SQLite job store and one folder per job. Description: docs/API.md.
Everything except api.py uses the standard library only.
"""
