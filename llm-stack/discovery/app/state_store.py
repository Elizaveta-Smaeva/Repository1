"""Durable Discovery state in PostgreSQL (separate schema)."""
import hashlib
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.types.json import Jsonb


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def durable_write(path, data, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class StateStore:
    def connect(self):
        return psycopg.connect(host=os.getenv('DISCOVERY_DB_HOST', 'postgres'),
            dbname=os.getenv('DISCOVERY_DB_NAME', 'litellm'),
            user=os.getenv('DISCOVERY_DB_USER', 'litellm'),
            password=os.environ['DISCOVERY_DB_PASSWORD'], connect_timeout=5,
            options='-c statement_timeout=10000')

    def initialize(self):
        with self.connect() as conn:
            conn.execute('SELECT pg_advisory_xact_lock(882107)')
            conn.execute('CREATE SCHEMA IF NOT EXISTS discovery')
            conn.execute('''CREATE TABLE IF NOT EXISTS discovery.state (
                kind text PRIMARY KEY, payload jsonb NOT NULL,
                updated_at timestamptz NOT NULL DEFAULT now())''')
            conn.execute('''CREATE TABLE IF NOT EXISTS discovery.versions (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                fingerprint text NOT NULL, payload jsonb NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now())''')
            conn.execute('''CREATE TABLE IF NOT EXISTS discovery.events (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                kind text NOT NULL, payload jsonb NOT NULL,
                created_at timestamptz NOT NULL DEFAULT clock_timestamp())''')
            conn.execute('CREATE INDEX IF NOT EXISTS discovery_events_time ON discovery.events(created_at)')
            conn.execute('''CREATE TABLE IF NOT EXISTS discovery.statistics (
                period_start timestamptz PRIMARY KEY, period_end timestamptz NOT NULL,
                payload jsonb NOT NULL)''')

    @staticmethod
    def put(conn, kind, payload):
        conn.execute('''INSERT INTO discovery.state(kind,payload) VALUES (%s,%s)
            ON CONFLICT(kind) DO UPDATE SET payload=EXCLUDED.payload, updated_at=now()''',
            (kind, Jsonb(payload)))

    @staticmethod
    def get(conn, kind):
        row = conn.execute('SELECT payload FROM discovery.state WHERE kind=%s', (kind,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def event(conn, kind, payload):
        conn.execute('INSERT INTO discovery.events(kind,payload) VALUES (%s,%s)', (kind, Jsonb(payload)))

    def previous_desired(self):
        with self.connect() as conn:
            row = self.get(conn, 'desired')
            return row['registry'] if row else {}

    def observe(self, observed, desired):
        digest = fingerprint(desired)
        with self.connect() as conn:
            previous = self.get(conn, 'desired')
            if not previous or previous['fingerprint'] != digest:
                version = conn.execute('INSERT INTO discovery.versions(fingerprint,payload) VALUES (%s,%s) RETURNING id',
                    (digest, Jsonb(desired))).fetchone()[0]
                self.put(conn, 'desired', {'version': version, 'fingerprint': digest, 'registry': desired})
                self.event(conn, 'desired_changed', {'version': version})
            else:
                version = previous['version']
            self.put(conn, 'observed', observed)
            return version, self.get(conn, 'applied'), self.get(conn, 'pending')

    def begin(self, version, gateway_hash):
        with self.connect() as conn:
            self.put(conn, 'pending', {'version': version, 'gateway_hash': gateway_hash,
                                     'attempt_at': datetime.now(timezone.utc).timestamp()})

    def mark_applied(self, version, registry, gateway_hash, yaml_text):
        with self.connect() as conn:
            old = self.get(conn, 'applied')
            self.put(conn, 'applied', {'version': version, 'registry': registry,
                      'gateway_hash': gateway_hash, 'litellm_yaml': yaml_text})
            conn.execute("DELETE FROM discovery.state WHERE kind='pending'")
            if not old or old['version'] != version or old['gateway_hash'] != gateway_hash:
                self.event(conn, 'applied', {'version': version})
            self.event(conn, 'reconcile_ok', {'version': version})

    def failure(self, kind, error_type):
        with self.connect() as conn:
            self.event(conn, kind, {'error_type': error_type})

    def collect_statistics(self, seconds):
        """Завершённые интервалы; отсутствие событий не доказывает uptime."""
        with self.connect() as conn:
            end = conn.execute('SELECT to_timestamp(floor((extract(epoch from now())-60) / %s) * %s)',
                (seconds, seconds)).fetchone()[0]
            delta = timedelta(seconds=seconds)
            first = conn.execute('SELECT min(created_at) FROM discovery.events').fetchone()[0]
            last = conn.execute('SELECT max(period_end) FROM discovery.statistics').fetchone()[0]
            start = last or (end - delta * max(1, int((end-first).total_seconds() // seconds)+1) if first else end-delta)
            for _ in range(288):
                if start + delta > end:
                    break
                stop = start + delta
                rows = conn.execute('SELECT kind,count(*) FROM discovery.events WHERE created_at >= %s AND created_at < %s GROUP BY kind', (start, stop))
                conn.execute('INSERT INTO discovery.statistics VALUES (%s,%s,%s) ON CONFLICT(period_start) DO NOTHING',
                    (start, stop, Jsonb({'event_counts': dict(rows)})))
                start = stop

    def snapshot(self, directory, keep):
        """Снимок реестра, не полный бэкап БД."""
        with self.connect() as conn:
            data = dict(conn.execute('SELECT kind,payload FROM discovery.state'))
        now = datetime.now(timezone.utc)
        path = Path(directory) / ('state-' + now.strftime('%Y%m%dT%H%M%S%fZ') + '.json')
        durable_write(path, json.dumps(data, ensure_ascii=False, indent=2))
        for old in sorted(path.parent.glob('state-*.json'))[:-keep]:
            old.unlink()
