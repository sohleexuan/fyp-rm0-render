"""Disposable local PostgreSQL, isolated from retained and hosted databases."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from uuid import uuid4

import pytest


REPOSITORY = Path(__file__).resolve().parents[1]
DEVELOPMENT = REPOSITORY.parents[2]
WORKSPACE = DEVELOPMENT.parent / 'fyp'
sys.path[:0] = [str(REPOSITORY / 'development/apps/replay-api/src'),
               str(REPOSITORY / 'fyp/src'), str(REPOSITORY / 'cloud_src')]

import psycopg
from psycopg import sql


@dataclass
class LocalDatabase:
    port: int
    name: str
    cluster_name: str

    def connect(self):
        connection = psycopg.connect(host='127.0.0.1', port=self.port, dbname=self.name,
            user='fyp_fr3_preview_app', connect_timeout=5, autocommit=True,
            options='-c timezone=UTC -c statement_timeout=10000 -c lock_timeout=5000')
        identity = connection.execute(
            "SELECT current_database(),current_user,current_setting('cluster_name')").fetchone()
        if identity != (self.name, 'fyp_fr3_preview_app', self.cluster_name):
            connection.close()
            raise RuntimeError('LOCAL_TEST_DATABASE_IDENTITY_MISMATCH')
        connection.autocommit = False
        return connection


def run_postgres(binary, *arguments):
    return subprocess.run([str(binary), *map(str, arguments)], check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)


@pytest.fixture(scope='session')
def postgres_cluster():
    default_binaries = WORKSPACE.parent / 'fyp-replay-p2-local-20260930-7836150f/postgresql-18.6/pgsql/bin'
    binaries = Path(os.environ.get('FYP_TEST_POSTGRES_BIN', str(default_binaries))).resolve()
    if not (binaries / 'initdb.exe').is_file():
        pytest.fail('LOCAL_POSTGRES_BINARY_REQUIRED')
    default_root = WORKSPACE / 'reports/deployment-source-archive-20261114'
    storage = Path(os.environ.get('FYP_TEST_POSTGRES_ROOT', str(default_root))).resolve()
    root = storage / ('postgres-' + uuid4().hex)
    root.mkdir(parents=True)
    data = root / 'data'
    cluster_name = 'fyp-source-archive-test-' + uuid4().hex
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    assert port not in (3003, 3303, 5440)
    run_postgres(binaries / 'initdb.exe', '-D', data, '-U', 'postgres', '-A', 'trust',
                 '--encoding=UTF8', '--no-locale')
    options = f'-h 127.0.0.1 -p {port} -c cluster_name={cluster_name}'
    run_postgres(binaries / 'pg_ctl.exe', '-D', data, '-l', root / 'postgres.log',
                 '-o', options, '-w', '-t', '30', 'start')
    (root / 'runtime.json').write_text(json.dumps(dict(host='127.0.0.1', port=port,
        cluster_name=cluster_name, data_directory=str(data))), encoding='utf-8')
    try:
        yield port, cluster_name
    finally:
        run_postgres(binaries / 'pg_ctl.exe', '-D', data, '-m', 'fast', '-w', '-t', '30', 'stop')


@pytest.fixture
def empty_pg_database(postgres_cluster):
    port, cluster_name = postgres_cluster
    name = 'fyp_archive_' + uuid4().hex
    with psycopg.connect(host='127.0.0.1', port=port, user='postgres', dbname='postgres',
                         autocommit=True, connect_timeout=5) as owner:
        owner.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    return LocalDatabase(port, name, cluster_name)


@pytest.fixture
def pg_database(empty_pg_database):
    database = empty_pg_database
    with psycopg.connect(host='127.0.0.1', port=database.port, user='postgres', dbname=database.name,
                         autocommit=True, connect_timeout=5,
                         options='-c timezone=UTC') as owner:
        owner.execute((REPOSITORY / 'cloud_src/init.sql').read_text())
        owner.execute((REPOSITORY / 'cloud_src/source_archive.sql').read_text())
        owner.execute((REPOSITORY / 'cloud_src/accepted_schedule.sql').read_text())
    return database
